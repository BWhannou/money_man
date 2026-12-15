"""Overview screen: net worth, recent changes, history chart, and grouped balance sheet."""

from collections.abc import Sequence

import flet as ft
import flet_charts as fc

from ..models.account import AccountSide
from .overview_model import OverviewModel, QuarterChange, format_chf, percent_ticks

# Reference palette (dataviz skill): light surface, text inks, categorical slot 1.
SURFACE = "#ffffff"
TEXT_PRIMARY = "#191919"
TEXT_SECONDARY = "#666666"
GRID = "#e6e6e6"
SERIES = "#257de0"


def tile(label: str, value: str, detail: str | None = None) -> ft.Control:
    controls: list[ft.Control] = [
        ft.Text(label, size=12, color=TEXT_SECONDARY),
        ft.Text(value, size=18, weight=ft.FontWeight.W_600, color=TEXT_PRIMARY),
    ]
    # Always three lines so that all tiles in a row have the same height.
    controls.append(ft.Text(detail or "", size=12, color=TEXT_SECONDARY))
    return ft.Container(
        content=ft.Column(controls, spacing=2),
        padding=12,
        border=ft.Border.all(1, GRID),
        border_radius=8,
        width=210,
    )


def _change_tile(label: str, change) -> ft.Control:
    if change is None:
        return tile(label, "-", "not enough history")
    return tile(label, format_chf(change.amount_minor, signed=True), f"since {change.since}")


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


def _balance_table(model: OverviewModel) -> ft.Control:
    columns: list[ft.Control] = []
    for side, title in ((AccountSide.ASSET, "Assets"), (AccountSide.LIABILITY, "Liabilities")):
        rows: list[ft.Control] = [
            ft.Row(
                [
                    ft.Text(title, size=16, weight=ft.FontWeight.W_600, color=TEXT_PRIMARY),
                    ft.Text(
                        format_chf(model.sheet.total_minor(side)),
                        size=16,
                        weight=ft.FontWeight.W_600,
                        color=TEXT_PRIMARY,
                    ),
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            )
        ]
        for group in (g for g in model.sheet.groups if g.side == side):
            rows.append(
                ft.Row(
                    [
                        ft.Text(group.name, weight=ft.FontWeight.W_600, color=TEXT_PRIMARY),
                        ft.Text(format_chf(group.total_minor), color=TEXT_PRIMARY),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                )
            )
            for line in group.lines:
                rows.append(
                    ft.Row(
                        [
                            ft.Text(f"   {line.name}", size=13, color=TEXT_SECONDARY),
                            ft.Text(format_chf(line.amount_minor), size=13, color=TEXT_SECONDARY),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    )
                )
        columns.append(ft.Container(ft.Column(rows, spacing=4), expand=True))
    return ft.Row(columns, spacing=48, vertical_alignment=ft.CrossAxisAlignment.START)


def overview_view(model: OverviewModel) -> list[ft.Control]:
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
                _change_tile("Since previous snapshot", model.since_previous),
                _change_tile("Over 12 months", model.over_year),
                tile("Assets", format_chf(model.assets_minor), f"on {model.as_of}"),
                tile("Liabilities", format_chf(model.liabilities_minor), f"on {model.as_of}"),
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
        ft.Divider(color=GRID),
        ft.Text(
            f"Balance sheet on {model.sheet.snapshot_date}",
            size=16,
            weight=ft.FontWeight.W_600,
            color=TEXT_PRIMARY,
        ),
        _balance_table(model),
    ]
