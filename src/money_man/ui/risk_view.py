"""The Finance screen's Risk section (Phase 5d slice 5, docs/finance.md)."""

from collections.abc import Sequence
from typing import Any

import flet as ft

from ..data.repository import Repository
from ..engine.risk import CurrencyLine
from ..services.risk import (
    CASH_TYPES,
    Limits,
    RiskView,
    euro_accounts,
    risk_view,
    save_risk_settings,
)
from .freedom_view import WIDTH, chf, francs, signed
from .overview import tile
from .shell import AppContext, note, other_action, subheading, text_field
from .table_style import header_row, line_row, text_cell
from .theme import FALL, GRID, OK, TEXT_SECONDARY

CASE_COLUMNS = (290, 105, 120, 105, 168)
COLUMNS = (420, 180, 200)


def months_text(value: float | None) -> str:
    return "–" if value is None else f"{value:.1f} months"


def tiles(view: RiskView) -> ft.Control:
    share, limits = view.employer_share, view.limits
    net = view.euro_net.amount_minor
    boxes = [
        tile(
            "UBS shares",
            "–" if share is None else f"{share * 100:.1f} %",
            "of net worth"
            + (f", limit {limits.employer_share * 100:g} %" if limits.employer_share else ""),
            width=203,
            border=GRID if limits.employer_share is None else FALL if view.over_share_minor else OK,
        ),
        tile(
            "Cash covers",
            months_text(view.cash_months),
            f"minimum {limits.months:g}" if limits.months else "without any income",
            width=203,
            border=GRID if limits.months is None else FALL if view.short_cash_minor else OK,
        ),
        tile(
            "Euro, net",
            chf(net),
            "you owe more than you own" if net < 0 else "owned less owed",
            width=203,
        ),
    ]
    if view.loans_minor and view.property_minor:
        gap = view.loans_minor - view.property_minor
        boxes.append(
            tile(
                "Loan / real estate",
                f"{view.loans_minor / view.property_minor * 100:.0f} %",
                f"{francs(abs(gap))} {'above' if gap > 0 else 'below'} the value",
                width=203,
            )
        )
    return ft.Row(boxes, spacing=12, wrap=True)


def _table(
    titles: Sequence[str], columns: Sequence[int], rows: Sequence[Sequence[str]], last_bold: bool
) -> list[ft.Control]:
    found: list[ft.Control] = [
        header_row(
            [
                text_cell(t, w, muted=True, size=12, right=i > 0)
                for i, (t, w) in enumerate(zip(titles, columns, strict=True))
            ],
            WIDTH,
        )
    ]
    for number, cells in enumerate(rows, 1):
        bold = last_bold and number == len(rows)
        found.append(
            line_row(
                [
                    text_cell(text, width, right=i > 0, bold=bold)
                    for i, (text, width) in enumerate(zip(cells, columns, strict=True))
                ],
                WIDTH,
            )
        )
    return found


def cases_table(view: RiskView) -> list[ft.Control]:
    def money(minor: int) -> str:
        return signed(minor) if minor else "–"

    def total(minor: int) -> str:
        worth = view.net_worth_minor
        return signed(minor) + (f" ({-minor / worth * 100:.0f} %)" if worth > 0 else "")

    rows = [
        (
            c.name,
            money(c.employer_minor),
            money(c.stocks_minor),
            money(c.pay_minor),
            total(c.total_minor),
        )
        for c in view.cases
    ]
    return _table(("Case", "UBS", "Other stocks", "Pay", "Total"), CASE_COLUMNS, rows, False)


def currency_table(view: RiskView) -> list[ft.Control]:
    def cells(line: CurrencyLine) -> tuple[str, str, str]:
        return line.name, francs(line.amount_minor), signed(line.fall_minor)

    found: list[ft.Control] = []
    if view.euro:
        found += _table(
            ("Euro", "CHF", "If the euro falls 10 %"),
            COLUMNS,
            [cells(x) for x in (*view.euro, view.euro_net)],
            True,
        )
    if view.foreign:
        found += _table(
            ("Other currencies, mostly the dollar", "CHF", "If they fall 10 %"),
            COLUMNS,
            [cells(view.foreign)],
            False,
        )
    return found


def _cash_accounts(repository: Repository) -> list[tuple[str, str]]:
    return [
        (a.id, a.name)
        for a in repository.list_accounts(include_archived=False)
        if a.account_type in CASH_TYPES
    ]


def _number(field: ft.TextField, name: str, highest: float) -> float | None:
    text = (field.value or "").replace("%", "").replace(",", ".").strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"{name}: enter a number.") from None
    if not 0 < value <= highest:
        raise ValueError(f"{name}: enter a number above 0, up to {highest:g}.")
    return value


def settings_form(ctx: AppContext, view: RiskView) -> None:
    limits = view.limits
    share = text_field(
        "UBS shares, at most (% of net worth)",
        f"{limits.employer_share * 100:g}" if limits.employer_share else "",
        width=400,
    )
    months = text_field(
        "Cash, at least (months of outflows)", f"{limits.months:g}" if limits.months else "", 400
    )
    chosen = ctx.read(euro_accounts)
    boxes = {
        account_id: ft.Checkbox(label=name, value=account_id in chosen)
        for account_id, name in ctx.read(_cash_accounts)
    }

    def save() -> bool:
        most = _number(share, "UBS shares", 100)
        new = Limits(None if most is None else most / 100, _number(months, "Cash", 120))
        euro = {account_id for account_id, box in boxes.items() if box.value}
        ctx.change(lambda r: save_risk_settings(r, new, euro), "Risk settings saved.")
        return True

    ctx.form(
        "Risk settings",
        [
            note("Your own limits: an action appears when one is passed. Empty: no limit."),
            share,
            months,
            note("Accounts held in euros (the SCPI and its loan are already counted):"),
            *boxes.values(),
        ],
        save,
    )


def risk_section(ctx: AppContext) -> list[ft.Control]:
    view = ctx.read(lambda r: risk_view(r))
    head: list[ft.Control] = [
        subheading("Risk"),
        ft.Text(
            "What could go wrong, and what it would cost",
            size=12,
            color=TEXT_SECONDARY,
            expand=True,
        ),
    ]
    if view is None:
        return [ft.Row(head, width=WIDTH), note("It needs a balance sheet.")]

    def edit(_: Any) -> None:
        settings_form(ctx, view)

    head.append(other_action("Settings", ft.Icons.TUNE, edit))
    controls: list[ft.Control] = [ft.Row(head, width=WIDTH), tiles(view)]
    if view.cases:
        controls += cases_table(view)
        controls.append(
            note(
                "Share of net worth in brackets. UBS: shares, unvested matches and bonus. Other "
                "stocks: the investment accounts and the pillar 3a, at the world index's worst 12 "
                "months in CHF since 2003, when UBS fell too. More on the Equity plan screen."
            )
        )
    controls += currency_table(view)
    if view.foreign:
        controls.append(
            note(
                "By the currency each fund is listed in: a world fund also holds some Swiss "
                "shares. Funds listed in CHF are left out, even when partly not hedged."
            )
        )
    controls += _table(
        ("If the salary stops", "CHF", "Covers"),
        COLUMNS,
        [(c.name, francs(c.amount_minor), months_text(c.months)) for c in view.covers],
        False,
    )
    if view.outflows_minor:
        text = f"Without any income, at {francs(view.outflows_minor)} a month (Cash projection)."
        if view.unemployment_minor:
            text += (
                f" Unemployment pay would bring about {francs(view.unemployment_minor)} a month "
                "before tax."
            )
        controls.append(note(text))
    return [*controls, ft.Divider(color=GRID)]
