"""The Investments screen's "By fund" view: one line per fund across the accounts that hold
it, opened onto its accounts; the accounts valued by hand (no units) follow."""

from decimal import Decimal

import flet as ft

from ..data.portfolio_store import CASH_ID
from ..models.money import round_to_francs
from ..services.investments import FundLine
from .overview import TEXT_SECONDARY
from .overview_model import format_chf
from .table_style import header_row, line_row, text_cell
from .theme import FALL as LOSS
from .theme import RISE as GAIN

OPEN_KEY = "investments_open_funds"
CHEVRON_W, FUND_W, VALUE_W, YTD_W, GAIN_W, SHARE_W, COST_W, YEAR_W, COUNT_W = (
    32,
    330,
    120,
    110,
    110,
    64,
    100,
    120,
    44,
)
TABLE_W = (
    (CHEVRON_W + FUND_W + VALUE_W + YTD_W + GAIN_W + SHARE_W + COST_W + YEAR_W + COUNT_W)
    + 8 * 8
    + 16
)


def _francs(minor: int, signed: bool = False) -> str:
    """CHF 1'234 (to the franc)."""
    return format_chf(round_to_francs(minor), signed=signed)[:-3]


def _signed(text: str, value: Decimal | int | None, width: int, size: int = 13) -> ft.Control:
    color = TEXT_SECONDARY if not value else (GAIN if value > 0 else LOSS)
    return ft.Container(
        ft.Text(text, size=size, color=color, text_align=ft.TextAlign.RIGHT),
        width=width,
        alignment=ft.Alignment.CENTER_RIGHT,
    )


def _ytd_cell(line: FundLine) -> ft.Control:
    """The year-to-date change and, under it, the day of the price the line uses."""
    color = TEXT_SECONDARY if not line.ytd else (GAIN if line.ytd > 0 else LOSS)
    rows: list[ft.Control] = [
        ft.Text(_pct(line.ytd, signed=True), size=13, color=color, text_align=ft.TextAlign.RIGHT)
    ]
    if line.price_date is not None:
        rows.append(
            ft.Text(
                f"({line.price_date:%d.%m})",
                size=11,
                color=TEXT_SECONDARY,
                text_align=ft.TextAlign.RIGHT,
                tooltip=f"Value, gain on cost and YTD use the price of {line.price_date:%d.%m.%Y}",
            )
        )
    return ft.Container(
        ft.Column(rows, spacing=0, horizontal_alignment=ft.CrossAxisAlignment.END),
        width=YTD_W,
        alignment=ft.Alignment.CENTER_RIGHT,
    )


def _pct(value: Decimal | None, places: int = 1, signed: bool = False) -> str:
    if value is None:
        return "–"
    return f"{value * 100:+.{places}f} %" if signed else f"{value * 100:.{places}f} %"


def _fund_cell(line: FundLine) -> ft.Control:
    where = [line.instrument_id, line.asset_class]
    if len(line.holdings) == 1:
        where.append(line.holdings[0].account)
    return ft.Container(
        ft.Column(
            [
                ft.Text(line.name, size=13, no_wrap=True, tooltip=line.name),
                ft.Text(" · ".join(where), size=11, color=TEXT_SECONDARY, no_wrap=True),
            ],
            spacing=0,
        ),
        width=FUND_W,
    )


def fund_table(
    ctx, lines: list[FundLine], typed: list[tuple[str, int]], year: int
) -> list[ft.Control]:
    """``typed``: the pension accounts valued by hand (name, value), shown after the funds."""
    opened: set[str] = ctx.state.extra.setdefault(OPEN_KEY, set())
    total = sum(f.value_minor for f in lines)

    def toggle(instrument_id: str) -> None:
        opened.symmetric_difference_update({instrument_id})
        ctx.render()

    rows: list[ft.Control] = [
        header_row(
            [
                text_cell("", CHEVRON_W),
                text_cell("Fund · held in", FUND_W, muted=True, size=12),
                text_cell("Value", VALUE_W, muted=True, right=True, size=12),
                text_cell("Price YTD (dd.mm)", YTD_W, muted=True, right=True, size=12),
                text_cell("Gain on cost", GAIN_W, muted=True, right=True, size=12),
                text_cell("Share", SHARE_W, muted=True, right=True, size=12),
                text_cell("Ongoing costs", COST_W, muted=True, right=True, size=12),
                text_cell("Cost a year (CHF)", YEAR_W, muted=True, right=True, size=12),
                text_cell("Accts", COUNT_W, muted=True, right=True, size=12),
            ],
            TABLE_W,
        )
    ]
    for line in lines:
        many = len(line.holdings) > 1
        is_open = line.instrument_id in opened
        chevron: ft.Control = (
            ft.IconButton(
                icon=ft.Icons.EXPAND_MORE if is_open else ft.Icons.CHEVRON_RIGHT,
                icon_size=18,
                tooltip="Hide the accounts" if is_open else "Show the accounts",
                on_click=lambda _, i=line.instrument_id: toggle(i),
                width=CHEVRON_W,
                height=CHEVRON_W,
                padding=0,
            )
            if many
            else text_cell("", CHEVRON_W)
        )
        cost = line.yearly_cost_minor
        rows.append(
            line_row(
                [
                    chevron,
                    _fund_cell(line),
                    text_cell(_francs(line.value_minor), VALUE_W, right=True),
                    _ytd_cell(line),
                    _signed(_francs(line.gain_minor, signed=True), line.gain_minor, GAIN_W),
                    text_cell(
                        _pct(Decimal(line.value_minor) / total) if total else "",
                        SHARE_W,
                        right=True,
                    ),
                    text_cell(_pct(line.expense_ratio, 2), COST_W, right=True, muted=True),
                    text_cell("" if cost is None else _francs(cost)[4:], YEAR_W, right=True),
                    text_cell(str(len(line.holdings)), COUNT_W, right=True, muted=True),
                ],
                TABLE_W,
            )
        )
        if many and is_open:
            for h in line.holdings:
                share = Decimal(h.value_minor) / line.value_minor if line.value_minor else None
                part = (
                    None
                    if line.expense_ratio is None
                    else int((line.expense_ratio * h.value_minor).to_integral_value())
                )
                rows.append(
                    ft.Container(
                        line_row(
                            [
                                text_cell("", CHEVRON_W),
                                text_cell(
                                    f"{h.account}  ·  {h.units.normalize():f} units",
                                    FUND_W,
                                    size=12,
                                ),
                                text_cell(_francs(h.value_minor), VALUE_W, right=True, size=12),
                                text_cell("", YTD_W),
                                _signed(
                                    _francs(h.gain_minor, signed=True), h.gain_minor, GAIN_W, 12
                                ),
                                text_cell(
                                    f"{_pct(share, 0)} of it",
                                    SHARE_W,
                                    right=True,
                                    muted=True,
                                    size=12,
                                ),
                                text_cell("", COST_W),
                                text_cell(
                                    "" if part is None else _francs(part)[4:],
                                    YEAR_W,
                                    right=True,
                                    size=12,
                                ),
                                text_cell("", COUNT_W),
                            ],
                            TABLE_W,
                            indent=16,
                        ),
                        bgcolor=ft.Colors.with_opacity(0.04, ft.Colors.ON_SURFACE),
                    )
                )
    costs = [f.yearly_cost_minor for f in lines if f.yearly_cost_minor is not None]
    held_cost = sum(f.value_minor for f in lines if f.expense_ratio is not None)
    rows.append(
        line_row(
            [
                text_cell("", CHEVRON_W),
                text_cell(
                    f"{len(lines)} fund" + ("" if len(lines) == 1 else "s"), FUND_W, bold=True
                ),
                text_cell(_francs(total), VALUE_W, right=True, bold=True),
                text_cell("", YTD_W),
                _signed(
                    _francs(sum(f.gain_minor for f in lines), signed=True),
                    sum(f.gain_minor for f in lines),
                    GAIN_W,
                ),
                text_cell("100 %" if total else "", SHARE_W, right=True),
                text_cell(
                    _pct(Decimal(sum(costs)) / total, 2) if total and held_cost else "",
                    COST_W,
                    right=True,
                    muted=True,
                ),
                text_cell(_francs(sum(costs))[4:] if costs else "", YEAR_W, right=True, bold=True),
                text_cell("", COUNT_W),
            ],
            TABLE_W,
            subtotal=True,
        )
    )
    for name, value in typed:
        rows.append(
            line_row(
                [
                    text_cell("", CHEVRON_W),
                    ft.Container(
                        ft.Row(
                            [
                                ft.Text(name, size=13),
                                ft.Text("typed, holdings not known", size=11, color=TEXT_SECONDARY),
                            ],
                            spacing=8,
                        ),
                        width=FUND_W,
                    ),
                    text_cell(_francs(value), VALUE_W, right=True),
                ],
                TABLE_W,
            )
        )
    rows.append(
        line_row(
            [
                text_cell("", CHEVRON_W),
                text_cell("Total", FUND_W, bold=True),
                text_cell(
                    _francs(total + sum(v for _, v in typed)), VALUE_W, right=True, bold=True
                ),
            ],
            TABLE_W,
            subtotal=True,
        )
    )
    missing = sum(1 for f in lines if f.ytd is None and f.instrument_id != CASH_ID)
    rows.append(
        ft.Text(
            "Each fund's line (value, gain on cost, YTD) uses its latest price, whose day is "
            "under the YTD: a fund publishing its price a day later (Vitainvest) shows an "
            f"older day. Price YTD: that price against the last price of {year - 1}, in CHF "
            "(currency moves included, distributions not)."
            + (
                f" {missing} fund(s) have no {year - 1} price yet: Fetch prices adds it."
                if missing
                else ""
            ),
            size=12,
            color=TEXT_SECONDARY,
        )
    )
    return rows
