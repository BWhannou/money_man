"""Importing UBS transaction lists, once a year: each portfolio's money in and out goes to
its account and checks the year-on-year split; the app's trades are compared with the
bank's and can be corrected to them (docs/import_workflows.md)."""

from datetime import date
from pathlib import Path
from typing import Any

import flet as ft

from ..config import UBS_TRANSACTIONS
from ..data.flow_store import FlowImport
from ..data.ubs_transactions_import import UbsTransactionList, parse_ubs_transactions
from ..engine.trade_check import BankTrade, TradeCheck
from ..models.money import amount_text
from ..services.ubs_transactions import trade_check
from .file_picker import import_files
from .shell import AppContext, dropdown, note

SKIP = "skip"
ACCOUNT_TYPES = ("investment", "retirement", "brokerage", "employee_equity", "other")
LISTED = 5  # trades listed per kind in the preview


async def pick_ubs_transactions(ctx: AppContext) -> None:
    await import_files(
        ctx,
        "UBS transaction lists (CSV)",
        ["csv"],
        lambda paths: ubs_transactions_dialog(ctx, paths),
        True,
        start_in=UBS_TRANSACTIONS,
    )


def _chf(minor: int) -> str:
    return f"CHF {amount_text(minor, grouped=True)}"


def corrections(check: TradeCheck) -> int:
    return len(check.missing) + len(check.differing) + len(check.extra)


def format_preview(
    portfolio: UbsTransactionList, period: tuple[date, date], check: TradeCheck | None
) -> str:
    start, end = period
    trades_in = sum(1 for t in portfolio.transactions if t.kind == "money in")
    trades_out = sum(1 for t in portfolio.transactions if t.kind == "money out")
    paid = sum(1 for t in portfolio.transactions if t.kind == "distribution")
    lines = [
        f"Portfolio {portfolio.short}: {len(portfolio.transactions)} transactions, "
        f"{start:%d.%m.%Y} to {end:%d.%m.%Y}",
        f"  Money in       {_chf(portfolio.money_in_minor):<14} {trades_in} purchase(s)",
        f"  Money out      {_chf(portfolio.money_out_minor):<14} {trades_out} sale(s)",
        f"  Distributions  {_chf(portfolio.distributions_minor):<14} {paid}, counted as market",
    ]
    other = [t for t in portfolio.transactions if t.kind == "other"]
    if other:
        lines.append(f"  Left out       {len(other)}: " + ", ".join(t.description for t in other))
    lines.append("  Replaces the account's flows in this period.")
    if check is None:
        return "\n".join(lines)
    lines.append(
        f"Trades: the bank {_chf(check.bank_minor)}, the app {_chf(check.recorded_minor)}; "
        f"{len(check.matched)} matched"
    )

    def listed(title: str, items: list[str]) -> None:
        if items:
            more = f", the first {LISTED}" if len(items) > LISTED else ""
            lines.append(f"  {title} ({len(items)}{more}):")
            lines.extend(f"    {item}" for item in items[:LISTED])

    listed("Not recorded in the app, per day", _per_day(check.missing))
    listed(
        "Amount differs",
        [f"{b.label} (app {amount_text(r.cash_minor, grouped=True)})" for b, r in check.differing],
    )
    listed(
        "In the app, not at the bank",
        [f"{r.trade_date:%d.%m.%Y} {r.instrument_id} {_chf(r.cash_minor)}" for r in check.extra],
    )
    listed(
        "Recorded in the app, not booked by the bank yet (kept)",
        [f"{r.trade_date:%d.%m.%Y} {r.instrument_id} {_chf(r.cash_minor)}" for r in check.pending],
    )
    unknown = [b for b in check.missing if b.instrument_id is None]
    if unknown:
        lines.append(
            f"  {len(unknown)} trade(s) in a fund the app does not have (sold before the "
            "positions export): correcting adds it as an instrument, without a position."
        )
    return "\n".join(lines)


def _per_day(trades: list[BankTrade]) -> list[str]:
    """The trades netted per day: "22.09.2025  2 trades  in 49.89  net +49.89"."""
    days: dict[date, list[BankTrade]] = {}
    for t in sorted(trades, key=lambda t: t.trade_date):
        days.setdefault(t.trade_date, []).append(t)
    lines = []
    for day, found in days.items():
        bought = sum(t.cash_minor for t in found if t.cash_minor > 0)
        sold = -sum(t.cash_minor for t in found if t.cash_minor < 0)
        parts = [f"{day:%d.%m.%Y}", f"{len(found)} trade{'s' if len(found) > 1 else ''}"]
        parts += [f"in {amount_text(bought, grouped=True)}"] if bought else []
        parts += [f"out {amount_text(sold, grouped=True)}"] if sold else []
        net = bought - sold
        parts.append(f"net {'+' if net > 0 else ''}{amount_text(net, grouped=True)}")
        lines.append("  ".join(parts))
    return lines


def ubs_transactions_dialog(ctx: AppContext, paths: list[Path]) -> None:
    lists: list[tuple[str, UbsTransactionList, tuple[date, date]]] = []
    problems: list[str] = []
    for path in paths:
        try:
            export = parse_ubs_transactions(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError) as error:
            problems.append(f"{path.name}: {error}")
            continue
        problems.extend(f"{path.name}: {e}" for e in export.errors + export.warnings)
        if export.period is not None:
            lists.extend((path.name, p, export.period) for p in export.portfolios)
    if not lists:
        ctx.notify("No transaction found: " + "; ".join(problems), error=True)
        return
    accounts = [
        a
        for a in ctx.read(lambda r: r.list_accounts())
        if a.active and a.account_type in ACCOUNT_TYPES
    ]
    options = [(SKIP, "Do not import")] + [(a.id, a.name) for a in accounts]
    pickers: list[ft.Dropdown] = []
    texts: list[ft.Text] = []
    boxes: list[ft.Checkbox] = []
    checks: list[tuple[str | None, TradeCheck | None]] = []
    rows: list[ft.Control] = []

    def build(index: int, account_id: str | None) -> None:
        _, portfolio, period = lists[index]
        check = (
            ctx.read(lambda r: trade_check(r, account_id, portfolio, period))
            if account_id
            else None
        )
        checks[index] = (account_id, check)
        texts[index].value = format_preview(portfolio, period, check)
        count = corrections(check) if check else 0
        boxes[
            index
        ].label = f"Correct the app's trades to the bank's ({count} change(s); positions unchanged)"
        boxes[index].visible = count > 0
        boxes[index].value = False

    for index, (_, portfolio, _) in enumerate(lists):
        known = ctx.read(lambda r, p=portfolio: r.ubs_portfolio_account(p.number))
        choice = dropdown(f"Account of portfolio {portfolio.short}", options, known or SKIP)
        pickers.append(choice)
        texts.append(ft.Text("", font_family="Consolas", size=11, selectable=True))
        boxes.append(ft.Checkbox(label="", value=False))
        checks.append((None, None))
        build(index, known)

        def changed(_: Any, i: int = index) -> None:
            value = pickers[i].value
            build(i, None if value in (None, SKIP) else value)
            ctx.page.update()

        choice.on_select = changed
        rows.extend([choice, texts[index], boxes[index]])

    def save() -> bool:
        imports: list[FlowImport] = []
        files: set[str] = set()
        for i, (name, portfolio, period) in enumerate(lists):
            value = pickers[i].value
            if value in (None, SKIP):
                continue
            account_id, check = checks[i]
            if account_id != value:
                raise ValueError("The preview is out of date: choose the account again.")
            if boxes[i].value and check is not None:
                item = FlowImport(
                    str(value),
                    portfolio,
                    period,
                    record=check.missing,
                    fix=[(r.id, b) for b, r in check.differing],
                    remove=[r.id for r in check.extra],
                )
            else:
                item = FlowImport(str(value), portfolio, period)
            imports.append(item)
            files.add(name)
        if not imports:
            raise ValueError("Choose the account of at least one portfolio.")
        return (
            ctx.change(
                lambda r: r.commit_ubs_transactions(", ".join(sorted(files)), imports),
                lambda res: (
                    f"{res[1]} transaction(s) imported from {len(imports)} portfolio(s)"
                    + (f", {res[2]} trade(s) corrected" if res[2] else "")
                    + ": the Overview checks the year-on-year split with them. Backup: "
                    f"{res[0].split(chr(92))[-1]}"
                ),
            )
            is not None
        )

    form = ctx.form(
        "Import UBS transaction lists",
        [
            note(
                "Once a year (in December, from 01.12 of last year): what was put into each "
                "portfolio and taken out of it. Purchases count as money in, sales as money "
                "out; dividends and capital gains stay in the portfolio and count as market. "
                "The bank's trades are compared with the app's: tick the box to correct the "
                "app's to them (record the missing, fix the amounts, remove the ones the bank "
                "does not have). Positions are left as they are: the positions export sets "
                "them. A backup is made first."
            ),
            *([note("; ".join(problems))] if problems else []),
            *rows,
        ],
        save,
    )
    if isinstance(form.content, ft.Column):
        form.content.width = 760
        form.content.scroll = ft.ScrollMode.AUTO
