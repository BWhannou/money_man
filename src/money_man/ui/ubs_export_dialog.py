"""Importing UBS positions exports: each portfolio into its account, after a preview of the
units and cost that change (docs/import_workflows.md)."""

from pathlib import Path
from typing import Any

import flet as ft

from ..config import default_workbook_path
from ..data.market_prices import yahoo_isin_symbol
from ..data.ubs_positions_import import UbsPortfolio, parse_ubs_positions
from ..services.ubs_export import (
    PortfolioPreview,
    Search,
    SymbolCache,
    classes_of,
    preview_portfolio,
    symbols_of,
)
from .overview_model import format_chf
from .shell import AppContext, dropdown, note

SKIP = "skip"


async def pick_ubs_exports(ctx: AppContext) -> None:
    picker = ft.FilePicker()
    ctx.page.services.append(picker)
    try:
        files = await picker.pick_files(
            dialog_title="UBS positions exports (CSV)",
            initial_directory=str(Path.home() / "Downloads")
            if (Path.home() / "Downloads").is_dir()
            else str(default_workbook_path().parent),
            allowed_extensions=["csv"],
            allow_multiple=True,
        )
    finally:
        ctx.page.services.remove(picker)
    paths = [Path(f.path) for f in files or [] if f.path]
    if paths:
        ubs_export_dialog(ctx, paths)


def _units(value: Any) -> str:
    return f"{value.normalize():f}"


def format_preview(preview: PortfolioPreview) -> str:
    p = preview.portfolio
    lines = [
        f"Portfolio {p.short}: {format_chf(p.value_minor)} on {p.as_of or '-'}"
        f" ({len(p.holdings)} securities)"
    ]
    for m in preview.matches:
        h = m.holding
        before = m.before
        units = (
            f"{_units(before.quantity)} -> {_units(h.units)}"
            if before and before.quantity != h.units
            else f"{_units(h.units)}"
        )
        cost = (
            f"cost {format_chf(before.cost_basis_minor)} -> {format_chf(h.cost_minor or 0)}"
            if before and before.cost_basis_minor != (h.cost_minor or 0)
            else f"cost {format_chf(h.cost_minor or 0)}"
        )
        target = f"{m.instrument_id} (by {m.how})" if m.instrument_id else "a new instrument"
        symbol = f"Yahoo {m.symbol}" if m.symbol else "not found on Yahoo"
        lines.append(f"  {h.isin}  {h.name[:40]:40}  {units:>18} units  {cost}")
        lines.append(f"      -> {target}, {symbol}, {m.asset_class}")
    for d in preview.dropped:
        lines.append(f"  {d.instrument_id}: {_units(d.quantity)} units, not in the export -> 0")
    if p.cash_minor or preview.cash_before:
        lines.append(f"  Cash: {format_chf(p.cash_minor)}")
    return "\n".join(lines)


def ubs_export_dialog(
    ctx: AppContext, paths: list[Path], search: Search = yahoo_isin_symbol
) -> None:
    portfolios: list[tuple[str, UbsPortfolio]] = []
    problems: list[str] = []
    for path in paths:
        try:
            export = parse_ubs_positions(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError) as error:
            problems.append(f"{path.name}: {error}")
            continue
        problems.extend(f"{path.name}: {e}" for e in export.errors)
        portfolios.extend((path.name, p) for p in export.portfolios)
    if not portfolios:
        ctx.notify("No portfolio found: " + "; ".join(problems), error=True)
        return
    symbols = SymbolCache(search)
    accounts = [
        a
        for a in ctx.read(lambda r: r.list_accounts())
        if a.active and a.account_type in ("investment", "retirement", "brokerage", "other")
    ]
    options = [(SKIP, "Do not import")] + [(a.id, a.name) for a in accounts]
    previews: list[PortfolioPreview] = []
    rows: list[ft.Control] = []

    def build(index: int, account_id: str | None) -> None:
        portfolio = portfolios[index][1]
        previews[index] = ctx.read(lambda r: preview_portfolio(r, portfolio, account_id, symbols))
        texts[index].value = format_preview(previews[index])

    texts: list[ft.Text] = []
    pickers: list[ft.Dropdown] = []
    for index, (_, portfolio) in enumerate(portfolios):
        known = ctx.read(lambda r, p=portfolio: r.ubs_portfolio_account(p.number))
        choice = dropdown(f"Account of portfolio {portfolio.short}", options, known or SKIP)
        text = ft.Text("", font_family="Consolas", size=11, selectable=True)
        texts.append(text)
        pickers.append(choice)
        previews.append(PortfolioPreview(portfolio, None))
        build(index, known)

        def changed(_: Any, i: int = index) -> None:
            value = pickers[i].value
            build(i, None if value in (None, SKIP) else value)
            ctx.page.update()

        choice.on_select = changed
        rows.extend([choice, text])

    def save() -> bool:
        chosen = [
            (pickers[i].value, previews[i])
            for i in range(len(portfolios))
            if pickers[i].value not in (None, SKIP)
        ]
        if not chosen:
            raise ValueError("Choose the account of at least one portfolio.")
        for value, preview in chosen:
            if preview.account_id != value:
                raise ValueError("The preview is out of date: choose the account again.")
        imports = [(str(value), p.portfolio, p.instrument_map) for value, p in chosen]
        files = ", ".join(sorted({name for name, _ in portfolios}))
        picked = [p for _, p in chosen]
        return (
            ctx.change(
                lambda r: r.commit_ubs_export(
                    files, imports, symbols_of(picked), classes_of(picked)
                ),
                lambda res: (
                    f"{res[1]} position(s) imported from {len(imports)} portfolio(s). "
                    "Fetch the prices, then set the balances. Backup: "
                    f"{res[0].split(chr(92))[-1]}"
                ),
            )
            is not None
        )

    form = ctx.form(
        "Import UBS positions exports",
        [
            note(
                "Sets each account's units and cost to the export's (UBS's cost). Rules and "
                "asset classes are kept; a fund no longer listed keeps 0 units. A backup is "
                "made first."
            ),
            *([note("; ".join(problems))] if problems else []),
            *rows,
        ],
        save,
    )
    if isinstance(form.content, ft.Column):
        form.content.width = 900
        form.content.scroll = ft.ScrollMode.AUTO
