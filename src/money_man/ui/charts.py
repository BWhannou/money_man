"""Chart building blocks shared by the Overview and Real estate screens.

Colours follow the reference palette of the dataviz method: categorical slots in their fixed,
validated order, assigned to a category once (a category keeps its colour on every chart);
an ordinal blue ramp for ordered buckets; one hue for magnitude-only bars. Values and labels
use the text inks, never the series colour; every chart has a legend with values or a table,
so colour is never the only key.
"""

import flet as ft
import flet_charts as fc

from .overview_model import Tick, format_chf, value_ticks

SURFACE = "#ffffff"
TEXT_PRIMARY = "#191919"
TEXT_SECONDARY = "#666666"
GRID = "#e6e6e6"
NEUTRAL = "#8c8c8c"  # net worth segment, "other" categories

CATEGORICAL = (
    "#257de0",  # 1 blue
    "#f47230",  # 2 orange
    "#00b894",  # 3 aqua
    "#f2a600",  # 4 yellow
    "#ee7fac",  # 5 magenta
    "#008a17",  # 6 green
    "#6a4ce2",  # 7 violet
    "#ec4647",  # 8 red
)
ORDINAL = ("#84b9f3", "#519ced", "#257de0", "#1b64be", "#0f4a96")  # blue 250 -> 650
MAGNITUDE = "#257de0"

CATEGORY_COLORS: dict[str, str] = {
    "cash": CATEGORICAL[0],
    "savings": CATEGORICAL[1],
    "investment": CATEGORICAL[2],
    "employee_equity": CATEGORICAL[3],
    "retirement": CATEGORICAL[4],
    "real_estate": CATEGORICAL[5],
    "other_asset": NEUTRAL,
    "credit_card": CATEGORICAL[6],
    "loans": CATEGORICAL[7],
    "other_debt": NEUTRAL,
}


def section(title: str, subtitle: str | None = None) -> list[ft.Control]:
    controls: list[ft.Control] = [
        ft.Text(title, size=16, weight=ft.FontWeight.W_600, color=TEXT_PRIMARY)
    ]
    if subtitle:
        controls.append(ft.Text(subtitle, size=12, color=TEXT_SECONDARY))
    return controls


def swatch(color: str) -> ft.Control:
    return ft.Container(width=12, height=12, bgcolor=color, border_radius=3)


def legend(items: list[tuple[str, str, str]]) -> ft.Control:
    """(label, colour, value text) per item."""
    return ft.Row(
        [
            ft.Row(
                [
                    swatch(color),
                    ft.Text(label, size=12, color=TEXT_PRIMARY),
                    ft.Text(value, size=12, color=TEXT_SECONDARY),
                ],
                spacing=6,
                tight=True,
            )
            for label, color, value in items
        ],
        wrap=True,
        spacing=18,
        run_spacing=6,
    )


def segmented_bar(
    segments: list[tuple[str, int, str]], scale_minor: int, width: int = 640, height: int = 28
) -> ft.Control:
    """A horizontal stacked bar; each segment (label, centimes, colour) is as wide as its
    share of ``scale_minor``; a 2 px surface gap separates segments."""
    shown = [(label, amount, color) for label, amount, color in segments if amount > 0]
    total = sum(amount for _, amount, _ in shown)
    cells: list[ft.Control] = []
    for index, (label, amount, color) in enumerate(shown):
        radius = ft.BorderRadius.only(
            top_left=4 if index == 0 else 0,
            bottom_left=4 if index == 0 else 0,
            top_right=4 if index == len(shown) - 1 else 0,
            bottom_right=4 if index == len(shown) - 1 else 0,
        )
        share = amount / total if total else 0
        cells.append(
            ft.Container(
                width=max(2, round(width * amount / scale_minor)) if scale_minor else 0,
                height=height,
                bgcolor=color,
                border_radius=radius,
                tooltip=f"{label}: {format_chf(amount)} ({share:.0%})",
            )
        )
    return ft.Row(cells, spacing=2, tight=True)


def hbars(
    rows: list[tuple[str, int, str, str]], label_width: int = 190, bar_width: int = 360
) -> ft.Control:
    """Labelled horizontal bars: (label, centimes, colour, detail), scaled to the largest."""
    largest = max((amount for _, amount, _, _ in rows), default=0)
    total = sum(max(amount, 0) for _, amount, _, _ in rows)
    lines: list[ft.Control] = []
    for label, amount, color, detail in rows:
        width = round(bar_width * amount / largest) if largest > 0 and amount > 0 else 0
        share = f"{amount / total:.0%}" if total else ""
        lines.append(
            ft.Row(
                [
                    ft.Text(label, size=13, color=TEXT_PRIMARY, width=label_width),
                    ft.Container(
                        ft.Container(
                            width=max(width, 2 if amount > 0 else 0),
                            height=18,
                            bgcolor=color,
                            border_radius=ft.BorderRadius.only(top_right=4, bottom_right=4),
                            tooltip=f"{label}: {format_chf(amount)}",
                        ),
                        width=bar_width,
                    ),
                    ft.Text(
                        format_chf(amount),
                        size=13,
                        color=TEXT_PRIMARY,
                        width=130,
                        text_align=ft.TextAlign.RIGHT,
                    ),
                    ft.Text(
                        share,
                        size=12,
                        color=TEXT_SECONDARY,
                        width=44,
                        text_align=ft.TextAlign.RIGHT,
                    ),
                    ft.Text(detail, size=12, color=TEXT_SECONDARY),
                ],
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        )
    return ft.Column(lines, spacing=6)


def _step(ticks: tuple[Tick, ...]) -> float | None:
    return ticks[1].value - ticks[0].value if len(ticks) > 1 else None


def _axis(ticks: tuple[Tick, ...], size: int = 48) -> fc.ChartAxis:
    step = _step(ticks)
    return fc.ChartAxis(
        labels=[
            fc.ChartAxisLabel(value=t.value, label=ft.Text(t.label, size=11, color=TEXT_SECONDARY))
            for t in ticks
        ],
        label_size=size,
        label_spacing=step,
    )


def stacked_bar_chart(
    columns: list[tuple[str, list[tuple[float, float, str]], str]],
    low: float,
    high: float,
    bottom_labels: dict[int, str],
    bar_width: float = 10,
    height: int = 280,
) -> ft.Control:
    """Stacked bars, one per column: (key, [(from_y, to_y, colour)], tooltip text).

    ``bottom_labels`` maps a column index to its axis label (e.g. the year at the first
    snapshot of each year). Values are CHF (floats, for plotting only)."""
    ticks = value_ticks(min(low, 0.0), max(high, 0.0))
    groups = []
    for index, (_, parts, tooltip) in enumerate(columns):
        bottom = min([p[0] for p in parts] + [0.0])
        top = max([p[1] for p in parts] + [0.0])
        groups.append(
            fc.BarChartGroup(
                x=index,
                rods=[
                    fc.BarChartRod(
                        from_y=bottom,
                        to_y=top,
                        width=bar_width,
                        color=SURFACE,
                        border_radius=0,
                        stack_items=[
                            fc.BarChartRodStackItem(from_y=a, to_y=b, color=color)
                            for a, b, color in parts
                        ],
                        tooltip=fc.BarChartRodTooltip(
                            text=tooltip,
                            text_style=ft.TextStyle(color=TEXT_PRIMARY, size=12),
                        ),
                    )
                ],
            )
        )
    step = _step(ticks)
    return fc.BarChart(
        groups=groups,
        min_y=ticks[0].value,
        max_y=ticks[-1].value,
        group_spacing=2,
        horizontal_grid_lines=fc.ChartGridLines(interval=step, color=GRID, width=1),
        left_axis=_axis(ticks),
        bottom_axis=fc.ChartAxis(
            labels=[
                fc.ChartAxisLabel(value=i, label=ft.Text(text, size=11, color=TEXT_SECONDARY))
                for i, text in bottom_labels.items()
            ],
            label_size=28,
        ),
        tooltip=fc.BarChartTooltip(
            bgcolor=SURFACE, border_radius=6, border_side=ft.BorderSide(1, GRID)
        ),
        interactive=True,
        height=height,
        expand=True,
    )


def stack(values: list[tuple[str, float, str]]) -> list[tuple[float, float, str]]:
    """Stack (key, value, colour) upwards from 0 for positives and downwards for negatives,
    in the given order."""
    up = down = 0.0
    parts = []
    for _, value, color in values:
        if value > 0:
            parts.append((up, up + value, color))
            up += value
        elif value < 0:
            parts.append((down + value, down, color))
            down += value
    return parts


def line_chart(
    series: list[tuple[str, list[tuple[float, float, str]], str, bool]],
    x_labels: dict[float, str],
    height: int = 260,
    band: tuple[float, float, str] | None = None,
    markers: dict[float, str] | None = None,
) -> ft.Control:
    """Lines: (name, [(x, y, tooltip)], colour, dashed). One value axis (same unit).
    ``band``: (low, high, colour), a shaded strip across the chart; ``markers``: x -> colour,
    a dot on the first line at that x."""
    values = [y for _, points, _, _ in series for _, y, _ in points]
    ticks = value_ticks(min(values + [0.0]), max(values + [0.0]))
    xs = [x for _, points, _, _ in series for x, _, _ in points]
    step = _step(ticks)
    marked = markers or {}

    def dot(index: int, x: float) -> fc.ChartCirclePoint | None:
        if index or x not in marked:
            return None
        return fc.ChartCirclePoint(color=marked[x], radius=4, stroke_color=SURFACE, stroke_width=1)

    lines = [
        fc.LineChartData(
            points=[
                fc.LineChartDataPoint(
                    x=x,
                    y=y,
                    point=dot(i, x),
                    tooltip=fc.LineChartDataPointTooltip(
                        text=text, text_style=ft.TextStyle(color=TEXT_PRIMARY, size=12)
                    ),
                )
                for x, y, text in points
            ],
            color=color,
            stroke_width=2,
            dash_pattern=[6, 4] if dashed else None,
            # No dots, except the markers (a hidden dot by default lets a point show one).
            point=fc.ChartCirclePoint(radius=0, color=ft.Colors.TRANSPARENT)
            if marked and i == 0
            else False,
        )
        for i, (_, points, color, dashed) in enumerate(series)
    ]
    if band is not None:
        low, high, shade = band
        lines.insert(
            0,
            fc.LineChartData(
                points=[
                    fc.LineChartDataPoint(x=x, y=high, show_tooltip=False)
                    for x in (min(xs), max(xs))
                ],
                color=shade,
                stroke_width=1,
                below_line_bgcolor=shade,
                below_line_cutoff_y=low,
                point=False,
            ),
        )
    return fc.LineChart(
        data_series=lines,
        min_y=ticks[0].value,
        max_y=ticks[-1].value,
        min_x=min(xs),
        max_x=max(xs),
        horizontal_grid_lines=fc.ChartGridLines(interval=step, color=GRID, width=1),
        left_axis=_axis(ticks),
        bottom_axis=fc.ChartAxis(
            labels=[
                fc.ChartAxisLabel(value=x, label=ft.Text(text, size=11, color=TEXT_SECONDARY))
                for x, text in x_labels.items()
            ],
            label_size=28,
            label_spacing=1,
            show_min=False,
            show_max=False,
        ),
        tooltip=fc.LineChartTooltip(
            bgcolor=SURFACE, border_radius=6, border_side=ft.BorderSide(1, GRID)
        ),
        interactive=True,
        height=height,
        expand=True,
    )
