"""The Finance screen's Returns and costs section (Phase 5d slice 4, docs/finance.md)."""

from itertools import groupby
from typing import Any

import flet as ft

from ..services.returns import (
    AccountReturn,
    ReturnsView,
    pension_rates,
    return_years,
    returns_view,
    save_pension_rate,
)
from .freedom_view import WIDTH, chf, francs, signed
from .overview import tile
from .shell import AppContext, dropdown, note, other_action, subheading, text_field
from .table_style import group_row, header_row, line_row, text_cell
from .theme import FALL, GRID, TEXT_SECONDARY

YEAR_KEY = "returns_year"
COLUMNS = (216, 100, 84, 92, 92, 76, 140)
TITLES = ("", "Result", "Return", "vs index", "Fund fees", "Fees, %", "")


def percent(value: float | None, digits: int = 1) -> str:
    return "–" if value is None else f"{value * 100:.{digits}f} %"


def tiles(view: ReturnsView) -> ft.Control:
    boxes = [
        tile("World index, in CHF", percent(view.index), "MSCI World, the reference", width=203)
    ]
    boxes += [
        tile(name.split(" (")[0], percent(rate), "before its insurance", width=203)
        for name, rate in view.loan_rates[:1]
    ]
    boxes += [
        tile(
            f"Fund fees {view.year}",
            chf(view.fund_fees_minor),
            "estimate, in the returns",
            width=203,
        ),
        tile(
            "Trade costs",
            "Not known",
            f"except share sales: {francs(view.trade_fees_minor)}",
            width=203,
        ),
    ]
    return ft.Row(boxes, spacing=12, wrap=True)


def account_row(account: AccountReturn, index: float | None) -> ft.Control:
    rate = account.rate
    against = (
        f"{(rate - index) * 100:+.1f} pts"
        if rate is not None and index is not None and account.compared
        else "–"
    )
    result = account.result_minor
    losing = FALL if result is not None and result < 0 else None
    cells = (
        ("–" if result is None else signed(result), losing),
        (percent(rate), losing),
        (against, None),
        ("–" if account.fees_minor is None else francs(account.fees_minor), None),
        (percent(account.fee_rate, 2), None),
    )
    return line_row(
        [
            text_cell(account.name, COLUMNS[0] - 14),
            *(
                text_cell(text, width, right=True, color=colour)
                for (text, colour), width in zip(cells, COLUMNS[1:6], strict=True)
            ),
            text_cell(account.why, COLUMNS[6], muted=True, size=11),
        ],
        WIDTH,
        indent=14,
    )


def table(view: ReturnsView) -> list[ft.Control]:
    rows: list[ft.Control] = [
        header_row(
            [
                text_cell(title, width, muted=True, size=12, right=0 < i < 6)
                for i, (title, width) in enumerate(zip(TITLES, COLUMNS, strict=True))
            ],
            WIDTH,
        )
    ]
    for group, accounts in groupby(view.accounts, key=lambda a: a.group):
        head = ft.Text(group or "Other", weight=ft.FontWeight.W_600, width=COLUMNS[0])
        rows.append(group_row([head], WIDTH))
        rows += [account_row(a, view.index) for a in accounts]
    return rows


def rate_form(ctx: AppContext, year: int) -> None:
    now = ctx.read(lambda r: pension_rates(r)).get(year)
    text = "" if now is None else f"{now * 100:g}"
    field = text_field(f"Interest rate credited for {year}, in %", text, width=400)

    def save() -> bool:
        typed = (field.value or "").replace("%", "").replace(",", ".").strip()
        rate = None
        if typed:
            try:
                rate = float(typed) / 100
            except ValueError:
                raise ValueError("The rate must be a number, e.g. 2.5.") from None
            if not 0 <= rate <= 0.3:
                raise ValueError("The rate must be between 0 and 30 %.")
        ctx.change(lambda r: save_pension_rate(r, year, rate), f"Pension interest {year} saved.")
        return True

    ctx.form(
        f"Pension interest {year}",
        [
            note(
                "From the pension fund's yearly letter or website. Empty: estimated from the "
                "rise between the December and January balance sheets."
            ),
            field,
        ],
        save,
    )


def returns_section(ctx: AppContext) -> list[ft.Control]:
    years = ctx.read(lambda r: return_years(r))
    head: list[ft.Control] = [
        subheading("Returns and costs"),
        ft.Text(
            "What each account earned, and its cost", size=12, color=TEXT_SECONDARY, expand=True
        ),
    ]
    chosen = ctx.state.extra.get(YEAR_KEY)
    year = chosen if chosen in years else (years[-1] if years else None)
    view = None if year is None else ctx.read(lambda r: returns_view(r, year))
    if year is None or view is None:
        return [
            ft.Row(head, width=WIDTH),
            note("It needs a balance sheet in December and one in the year after."),
        ]
    if len(years) > 1:

        def choose(e: Any) -> None:
            ctx.state.extra[YEAR_KEY] = int(e.control.value)
            ctx.render()

        picker = dropdown("Year", [(str(y), str(y)) for y in years], str(year), 120)
        picker.on_select = choose
        head.append(picker)

    def edit(_: Any) -> None:
        rate_form(ctx, year)

    head.append(other_action("Pension interest", ft.Icons.EDIT_OUTLINED, edit))
    return [
        ft.Row(head, width=WIDTH),
        tiles(view),
        *table(view),
        note(
            f"From the balance sheet of {view.start:%d.%m.%Y} to {view.end:%d.%m.%Y}. The return "
            "leaves out the money you added or took out; dividends and rents paid out count. "
            "The index covers the whole year, while money added later had less time: the "
            "difference is indicative."
        ),
        note(
            "Fund fees: today's funds' expense ratios on the year's average balance. Stamp duty "
            "and brokerage are not in the UBS transaction list, so they are not deducted. No "
            "transaction list: the account has none from the start of the year. Pillar 2: its "
            "interest shows in the January balance sheet."
        ),
        ft.Divider(color=GRID),
    ]
