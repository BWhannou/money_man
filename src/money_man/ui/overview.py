"""Overview screen: net worth, recent changes and the quarterly history chart (the balance
sheet itself is on the Balance sheet screen)."""

from collections.abc import Callable, Sequence

import flet as ft
import flet_charts as fc

from ..engine.year_on_year import AccountCheck, YearChange, average
from ..models.money import amount_text
from .overview_model import OverviewModel, QuarterChange, format_chf, percent_ticks

# Reference palette (dataviz skill): light surface, text inks, categorical slot 1.
SURFACE = "#ffffff"
TEXT_PRIMARY = "#191919"
TEXT_SECONDARY = "#666666"
GRID = "#e6e6e6"
SERIES = "#257de0"


def tile(
    label: str,
    value: str,
    detail: str | None = None,
    more: str | None = None,
    width: int = 210,
    border: str = GRID,
    extra: str | None = None,
) -> ft.Control:
    controls: list[ft.Control] = [
        ft.Text(label, size=12, color=TEXT_SECONDARY),
        ft.Text(value, size=18, weight=ft.FontWeight.W_600, color=TEXT_PRIMARY),
    ]
    # Always three lines (four with ``more``, "" included) so that tiles in a row match.
    controls.append(ft.Text(detail or "", size=12, color=TEXT_SECONDARY))
    if more is not None:
        controls.append(ft.Text(more, size=12, color=TEXT_SECONDARY))
    if extra is not None:  # one line more, in a row whose tiles all pass it
        controls.append(ft.Text(extra, size=12, color=SERIES))
    return ft.Container(
        content=ft.Column(controls, spacing=2),
        padding=12,
        border=ft.Border.all(1, border),
        border_radius=8,
        width=width,
    )


def _change_tile(label: str, change, extra: str | None = None) -> ft.Control:
    if change is None:
        return tile(label, "-", "not enough history", more="", extra=extra)
    return tile(
        label,
        format_chf(change.amount_minor, signed=True),
        f"since {change.since}",
        more="",
        extra=extra,
    )


def _pct(value: float) -> str:
    return f"{value * 100:+.1f} %"


def year_tile(changes: Sequence[YearChange]) -> ft.Control:
    """The latest year-on-year change, the 12-month average, and its split."""
    latest = changes[-1] if changes else None
    if latest is None or latest.relative is None:
        return tile("Year on year", "-", "not enough history", more="", width=280)
    mean = average(changes)
    detail = f"since {latest.start:%d.%m.%Y}" + (
        f" · 12-month avg {_pct(mean)}" if mean is not None else ""
    )
    new, market = latest.new_money, latest.market
    check = latest.check
    checked, lost = latest.checked_market, latest.checked_loss
    if checked is not None and lost is not None:
        more = (
            f"new money {_pct(latest.relative - checked - lost)} · market {_pct(checked)}"
            + (f" · loss {_pct(lost)}" if check.loss_minor else "")
            + " (checked)"
        )
    elif new is not None and market is not None:
        more = f"new money {_pct(new)} · market and other {_pct(market)}" + (
            " (estimate)" if check.accounts else ""
        )
    else:
        more = f"split: needs a payslip for each month since {latest.start:%m.%Y}"
    extra = None
    if check.accounts:
        total = len(check.accounts) + len(check.unchecked)
        extra = (
            f"checked: {len(check.accounts)} of {total} accounts, market "
            f"{format_chf(check.market_minor, signed=True)}"
            + (f", loss {format_chf(check.loss_minor, signed=True)}" if check.loss_minor else "")
        )
    return tile(
        "Year on year",
        f"{_pct(latest.relative)}   {format_chf(latest.change_minor, signed=True)}",
        detail,
        more=more,
        width=340,
        border=SERIES,
        extra=extra,
    )


def _amount(minor: int, signed: bool = False) -> str:
    text = amount_text(minor, grouped=True)
    return ("+" + text if signed and minor > 0 else text).replace("-", "\u2212")


def check_section(
    changes: Sequence[YearChange], on_loss: Callable[[str, bool], None] | None = None
) -> list[ft.Control]:
    """The latest year checked account by account: the investment accounts with the banks'
    transaction lists, the others with what the app records."""
    latest = changes[-1] if changes else None
    if latest is None or not latest.check.accounts:
        return []
    check = latest.check

    def cells(
        texts: list[str],
        color: str = TEXT_PRIMARY,
        colors: list[str] | None = None,
        end: ft.Control | None = None,
    ) -> ft.Row:
        widths = [200, 105, 105, 105, 105, 190]
        return ft.Row(
            [
                ft.Text(
                    t,
                    size=13,
                    width=w,
                    color=(colors or [color] * 6)[i],
                    text_align=ft.TextAlign.RIGHT if 0 < i < 5 else ft.TextAlign.LEFT,
                )
                for i, (t, w) in enumerate(zip(texts, widths, strict=True))
            ]
            + ([end] if end is not None else []),
            spacing=8,
        )

    def switch(a: AccountCheck) -> ft.Control | None:
        mark = on_loss
        if mark is None:
            return None
        return ft.Switch(
            label="Count as a loss",
            value=a.loss,
            label_text_style=ft.TextStyle(size=12, color=TEXT_SECONDARY),
            on_change=lambda e, i=a.account_id: mark(i, bool(e.control.value)),
        )

    rows = [cells(["Account", "Change", "Money put in", "Market", "Loss", "From"], TEXT_SECONDARY)]
    for a in check.accounts:
        rows.append(
            cells(
                [
                    a.name,
                    _amount(a.end_minor - a.start_minor, signed=True),
                    _amount(a.money_in_minor),
                    "" if a.loss else _amount(a.market_minor, signed=True),
                    _amount(a.loss_minor, signed=True) if a.loss else "",
                    a.source,
                ],
                colors=[TEXT_PRIMARY] * 3
                + [LOSS if a.market_minor < 0 else TEXT_PRIMARY, LOSS, TEXT_SECONDARY],
                end=switch(a),
            )
        )
    if len(check.accounts) > 1:
        rows.append(
            cells(
                [
                    "Total",
                    _amount(sum(a.end_minor - a.start_minor for a in check.accounts), True),
                    _amount(sum(a.money_in_minor for a in check.accounts)),
                    _amount(check.market_minor, signed=True),
                    _amount(check.loss_minor, signed=True) if check.loss_minor else "",
                    "",
                ]
            )
        )
    tail = (
        f"Not checked yet ({len(check.unchecked)}): {', '.join(check.unchecked)}: import "
        "their transaction lists. Once all are checked, the tile shows the checked split "
        "instead of the estimate."
        if check.unchecked
        else "Every account with a market part is checked: the tile shows the checked split."
    )
    return [
        ft.Text(
            "Checked account by account",
            size=16,
            weight=ft.FontWeight.W_600,
            color=TEXT_PRIMARY,
        ),
        ft.Text(
            f"Year {latest.start:%d.%m.%Y} to {latest.end:%d.%m.%Y} · market = change − "
            "money put in; an account counted as a loss (a loan not repaid) is apart from "
            "the market. Investment accounts: their transaction lists (Investments screen, "
            '"Import UBS transactions", once a year). The others: what the app records '
            "(payslips, standing orders, the equity plan, the loan schedule, transfers).",
            size=12,
            color=TEXT_SECONDARY,
        ),
        *rows,
        ft.Text(tail, size=12, color=TEXT_SECONDARY),
    ]


NEW_MONEY = "#257de0"  # categorical slot 1
MARKET = "#f47230"  # categorical slot 2
UNSPLIT = "#b3b3b3"  # the total, when the split is not known
SHOWN_YEARS = 12  # the bars of the average


def year_chart(changes: Sequence[YearChange]) -> ft.Control:
    """The last 12 year-on-year changes, split into new money and market and other, with
    their average dashed. A part below zero is drawn below the axis."""
    shown = [c for c in changes[-SHOWN_YEARS:] if c.relative is not None]
    lows, highs = [0.0], [0.0]
    for c in shown:
        new, market = c.new_money, c.market
        if new is None or market is None:
            lows.append(c.relative or 0.0)
            highs.append(c.relative or 0.0)
        else:
            lows += [new, min(market, 0.0)]
            highs += [new + max(market, 0.0), new]
    ticks = percent_ticks(min(lows), max(highs))
    low_tick, high_tick = ticks[0].value, ticks[-1].value
    step = (ticks[1].value - low_tick) if len(ticks) > 1 else None
    groups, labels = [], []
    for index, c in enumerate(shown):
        total = c.relative or 0.0
        new, market = c.new_money, c.market
        tip = (
            f"{c.start:%d.%m.%Y} -> {c.end:%d.%m.%Y}\n{_pct(total)}  "
            f"{format_chf(c.change_minor, signed=True)}"
        )
        if new is None or market is None or c.market_minor is None:
            items = [fc.BarChartRodStackItem(min(0.0, total), max(0.0, total), UNSPLIT)]
            tip += "\nnot split: a month without a payslip"
        else:
            items = [fc.BarChartRodStackItem(min(0.0, new), max(0.0, new), NEW_MONEY)]
            if market >= 0:
                items.append(fc.BarChartRodStackItem(max(new, 0.0), max(new, 0.0) + market, MARKET))
            else:
                items.append(fc.BarChartRodStackItem(market, 0.0, MARKET))
            tip += (
                f"\nnew money {_pct(new)}  {format_chf(c.new_money_minor or 0, signed=True)}"
                f"\nmarket and other {_pct(market)}  {format_chf(c.market_minor, signed=True)}"
            )
        groups.append(
            fc.BarChartGroup(
                x=index,
                rods=[
                    fc.BarChartRod(
                        from_y=min(item.from_y for item in items),
                        to_y=max(item.to_y for item in items),
                        width=22,
                        color=ft.Colors.TRANSPARENT,
                        border_radius=0,
                        stack_items=items,
                        tooltip=fc.BarChartRodTooltip(
                            text=tip, text_style=ft.TextStyle(color=TEXT_PRIMARY, size=12)
                        ),
                    )
                ],
            )
        )
        text = f"{c.end:%b}" + (f"\n{c.end.year}" if c.end.month == 1 or index == 0 else "")
        labels.append(
            fc.ChartAxisLabel(
                value=index,
                label=ft.Text(text, size=11, color=TEXT_SECONDARY, text_align=ft.TextAlign.CENTER),
            )
        )
    bars = fc.BarChart(
        groups=groups,
        min_y=low_tick,
        max_y=high_tick,
        group_spacing=8,
        horizontal_grid_lines=fc.ChartGridLines(interval=step, color=GRID, width=1),
        left_axis=fc.ChartAxis(
            labels=[
                fc.ChartAxisLabel(
                    value=t.value, label=ft.Text(t.label, size=11, color=TEXT_SECONDARY)
                )
                for t in ticks
            ],
            label_size=48,
            label_spacing=step,
        ),
        bottom_axis=fc.ChartAxis(labels=labels, label_size=36),
        tooltip=fc.BarChartTooltip(
            bgcolor=SURFACE, border_radius=6, border_side=ft.BorderSide(1, GRID)
        ),
        interactive=True,
        height=280,
        expand=True,
    )
    mean = average(changes)
    if mean is None:
        return bars
    return ft.Stack(
        [bars, ft.TransparentPointer(content=_average_line(mean, ticks, step))], height=280
    )


def _key(color: str, text: str, dashed: bool = False) -> ft.Control:
    mark = (
        ft.Text("- -", size=12, color=AVERAGE, weight=ft.FontWeight.BOLD)
        if dashed
        else ft.Container(width=10, height=10, bgcolor=color, border_radius=2)
    )
    return ft.Row([mark, ft.Text(text, size=12, color=TEXT_SECONDARY)], spacing=4, tight=True)


def year_section(changes: Sequence[YearChange]) -> list[ft.Control]:
    if not changes:
        return []
    mean = average(changes)
    keys = [
        _key(NEW_MONEY, "New money (saving + investment)"),
        _key(MARKET, "Market and other"),
    ]
    if any(c.new_money is None for c in changes[-SHOWN_YEARS:]):
        keys.append(_key(UNSPLIT, "Total, not split"))
    if mean is not None:
        keys.append(_key(AVERAGE, f"12-month average {_pct(mean)}", dashed=True))
    return [
        ft.Text(
            "Year-on-year change in net worth",
            size=16,
            weight=ft.FontWeight.W_600,
            color=TEXT_PRIMARY,
        ),
        ft.Text(
            "Each balance sheet against the one closest to a year before, relative to net "
            "worth then. New money is what the cash flow statement kept over those months "
            "(after-tax income, with the employer's money, less spending); market and other "
            "is the rest: fund prices, the house, pension updates, the loan's exchange rate "
            "and spending the app does not see. The split needs a payslip for each month.",
            size=12,
            color=TEXT_SECONDARY,
        ),
        ft.Row(keys, spacing=16),
        ft.Container(year_chart(changes), padding=ft.Padding.only(right=16, top=8)),
    ]


GAIN = "#257de0"  # diverging pair: blue for a rise, red for a fall (sign also in labels)
LOSS = "#ec4647"
AVERAGE = "#4d4d4d"  # neutral ink for the reference line
GAIN_LIGHT = "#84b9f3"  # the quarter in progress
LOSS_LIGHT = "#f4a0a0"


def quarter_chart(changes: Sequence[QuarterChange]) -> ft.Control:
    """Bars of the relative change per quarter, with the compounded average dashed."""
    quarters = [q for q in changes if q.relative is not None]
    values = [q.relative or 0.0 for q in quarters]
    ticks = percent_ticks(min(values), max(values))
    low_tick, high_tick = ticks[0].value, ticks[-1].value
    step = (ticks[1].value - low_tick) if len(ticks) > 1 else None
    groups = []
    labels = []
    for index, q in enumerate(quarters):
        value = q.relative or 0.0
        groups.append(
            fc.BarChartGroup(
                x=index,
                rods=[
                    fc.BarChartRod(
                        from_y=0,
                        to_y=value,
                        width=22,
                        color=(GAIN if value >= 0 else LOSS)
                        if q.complete
                        else (GAIN_LIGHT if value >= 0 else LOSS_LIGHT),
                        border_radius=ft.BorderRadius.only(
                            top_left=4 if value >= 0 else 0,
                            top_right=4 if value >= 0 else 0,
                            bottom_left=0 if value >= 0 else 4,
                            bottom_right=0 if value >= 0 else 4,
                        ),
                        tooltip=fc.BarChartRodTooltip(
                            text=f"{q.label}{' (from ' + str(q.start) + ')' if q.partial else ''}"
                            f"{'' if q.complete else ' (to ' + str(q.end) + ', in progress)'}"
                            f"\n{value * 100:+.1f} %  {format_chf(q.change_minor, signed=True)}"
                            f"\n{format_chf(q.start_minor)} -> {format_chf(q.end_minor)}",
                            text_style=ft.TextStyle(color=TEXT_PRIMARY, size=12),
                        ),
                    )
                ],
            )
        )
        text = f"Q{q.quarter}" + (f"\n{q.year}" if q.quarter == 1 or index == 0 else "")
        labels.append(
            fc.ChartAxisLabel(
                value=index,
                label=ft.Text(text, size=11, color=TEXT_SECONDARY, text_align=ft.TextAlign.CENTER),
            )
        )
    bars = fc.BarChart(
        groups=groups,
        min_y=low_tick,
        max_y=high_tick,
        group_spacing=8,
        horizontal_grid_lines=fc.ChartGridLines(interval=step, color=GRID, width=1),
        left_axis=fc.ChartAxis(
            labels=[
                fc.ChartAxisLabel(
                    value=t.value, label=ft.Text(t.label, size=11, color=TEXT_SECONDARY)
                )
                for t in ticks
            ],
            label_size=48,
            label_spacing=step,
        ),
        bottom_axis=fc.ChartAxis(labels=labels, label_size=36),
        tooltip=fc.BarChartTooltip(
            bgcolor=SURFACE, border_radius=6, border_side=ft.BorderSide(1, GRID)
        ),
        interactive=True,
        height=280,
        expand=True,
    )
    average = average_quarter(changes)
    if average is None:
        return bars
    return ft.Stack(
        [bars, ft.TransparentPointer(content=_average_line(average, ticks, step))],
        height=280,
    )


def _average_line(average: float, ticks, step: float | None) -> ft.Control:
    """A dashed horizontal line at ``average``, drawn by a transparent line chart laid over
    the bars with the same value range and the same axis space, so the plot areas match.
    Bar charts have no reference lines in flet-charts."""
    hidden = ft.Colors.TRANSPARENT
    return fc.LineChart(
        data_series=[
            fc.LineChartData(
                points=[
                    fc.LineChartDataPoint(x=0, y=average),
                    fc.LineChartDataPoint(x=1, y=average),
                ],
                color=AVERAGE,
                stroke_width=1.5,
                dash_pattern=[6, 4],
                point=False,
            )
        ],
        min_x=0,
        max_x=1,
        min_y=ticks[0].value,
        max_y=ticks[-1].value,
        left_axis=fc.ChartAxis(
            labels=[
                fc.ChartAxisLabel(value=t.value, label=ft.Text(t.label, size=11, color=hidden))
                for t in ticks
            ],
            label_size=48,
            label_spacing=step,
        ),
        bottom_axis=fc.ChartAxis(
            labels=[
                fc.ChartAxisLabel(value=x, label=ft.Text("Q1\n2000", size=11, color=hidden))
                for x in (0, 1)
            ],
            label_size=36,
            label_spacing=1,
        ),
        bgcolor=hidden,
        interactive=False,
        height=280,
        expand=True,
    )


def _full_quarters(changes: Sequence[QuarterChange]) -> list[QuarterChange]:
    return [q for q in changes if q.relative is not None and not q.partial and q.complete]


def average_quarter(changes: Sequence[QuarterChange]) -> float | None:
    """Compounded average change per full quarter (geometric mean)."""
    quarters = _full_quarters(changes)
    if not quarters:
        return None
    growth = 1.0
    for q in quarters:
        growth *= 1 + (q.relative or 0.0)
    return growth ** (1 / len(quarters)) - 1


def quarter_summary(changes: Sequence[QuarterChange]) -> str:
    quarters = _full_quarters(changes)
    per_quarter = average_quarter(changes)
    if not quarters or per_quarter is None:
        return ""
    up = sum(1 for q in quarters if q.change_minor > 0)
    best = max(quarters, key=lambda q: q.relative or 0.0)
    worst = min(quarters, key=lambda q: q.relative or 0.0)
    return (
        f"{up} of {len(quarters)} full quarters up; average (dashed line) "
        f"{per_quarter * 100:+.1f} % a quarter "
        f"(compounded, {((1 + per_quarter) ** 4 - 1) * 100:+.1f} % a year). Best "
        f"{best.label} {(best.relative or 0) * 100:+.1f} %, worst {worst.label} "
        f"{(worst.relative or 0) * 100:+.1f} %."
    )


def overview_view(
    model: OverviewModel, on_loss: Callable[[str, bool], None] | None = None
) -> list[ft.Control]:
    """``on_loss``: marks an account of the check as a loss (the switch on its row)."""
    checked = bool(model.year_changes) and bool(model.year_changes[-1].check.accounts)
    extra = "" if checked else None  # the year tile's line "checked: ...": the row matches
    return [
        ft.Text("Net worth", size=14, color=TEXT_SECONDARY),
        ft.Text(
            format_chf(model.net_worth_minor),
            size=36,
            weight=ft.FontWeight.BOLD,
            color=TEXT_PRIMARY,
        ),
        ft.Text(f"As of {model.as_of}", size=12, color=TEXT_SECONDARY),
        ft.Row(
            [
                _change_tile("Since previous snapshot", model.since_previous, extra),
                year_tile(model.year_changes),
                tile(
                    "Assets",
                    format_chf(model.assets_minor),
                    f"on {model.as_of}",
                    more="",
                    extra=extra,
                ),
                tile(
                    "Liabilities",
                    format_chf(model.liabilities_minor),
                    f"on {model.as_of}",
                    more="",
                    extra=extra,
                ),
            ],
            wrap=True,
            spacing=12,
        ),
        ft.Text(
            "Quarterly change in net worth", size=16, weight=ft.FontWeight.W_600, color=TEXT_PRIMARY
        ),
        ft.Text(
            "Change from the last snapshot of the previous quarter to the last snapshot of the "
            "quarter, relative to net worth at the start; a lighter bar is the quarter in "
            "progress. Hover a bar for the amounts.",
            size=12,
            color=TEXT_SECONDARY,
        ),
        ft.Container(quarter_chart(model.quarters), padding=ft.Padding.only(right=16, top=8)),
        ft.Text(quarter_summary(model.quarters), size=12, color=TEXT_SECONDARY),
        *year_section(model.year_changes),
        *check_section(model.year_changes, on_loss),
    ]
