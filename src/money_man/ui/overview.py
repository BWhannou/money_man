"""Overview screen: net worth, recent changes, history chart, and grouped balance sheet."""

import flet as ft
import flet_charts as fc

from ..models.account import AccountSide
from .overview_model import OverviewModel, format_chf

# Reference palette (dataviz skill): light surface, text inks, categorical slot 1.
SURFACE = "#ffffff"
TEXT_PRIMARY = "#191919"
TEXT_SECONDARY = "#666666"
GRID = "#e6e6e6"
SERIES = "#257de0"


def _tile(label: str, value: str, detail: str | None = None) -> ft.Control:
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
        return _tile(label, "-", "not enough history")
    return _tile(label, format_chf(change.amount_minor, signed=True), f"since {change.since}")


def _chart(model: OverviewModel) -> ft.Control:
    points = [
        fc.LineChartDataPoint(
            x=p.x,
            y=p.y,
            tooltip=fc.LineChartDataPointTooltip(
                text=f"{p.snapshot_date}\n{format_chf(p.net_worth_minor)}",
                text_style=ft.TextStyle(color=TEXT_PRIMARY, size=12),
            ),
        )
        for p in model.points
    ]
    y_ticks = model.y_ticks
    y_step = y_ticks[1].value - y_ticks[0].value if len(y_ticks) > 1 else None
    return fc.LineChart(
        data_series=[
            fc.LineChartData(
                points=points,
                color=SERIES,
                stroke_width=2,
                curved=False,
                point=fc.ChartCirclePoint(
                    radius=3, color=SERIES, stroke_color=SURFACE, stroke_width=2
                ),
            )
        ],
        min_y=model.y_ticks[0].value,
        max_y=model.y_ticks[-1].value,
        min_x=model.points[0].x - 10,
        max_x=model.points[-1].x + 10,
        horizontal_grid_lines=fc.ChartGridLines(
            interval=y_step,
            color=GRID,
            width=1,
        ),
        left_axis=fc.ChartAxis(
            labels=[
                fc.ChartAxisLabel(
                    value=t.value, label=ft.Text(t.label, size=11, color=TEXT_SECONDARY)
                )
                for t in y_ticks
            ],
            label_size=48,
            # Flet draws a custom label only where it would place one itself: align the
            # spacing with the ticks.
            label_spacing=y_step,
        ),
        bottom_axis=fc.ChartAxis(
            labels=[
                fc.ChartAxisLabel(
                    value=t.value, label=ft.Text(t.label, size=11, color=TEXT_SECONDARY)
                )
                for t in model.x_ticks
            ],
            label_size=28,
            label_spacing=1,  # one position per day, so 1 January always gets its label
            show_min=False,
            show_max=False,
        ),
        tooltip=fc.LineChartTooltip(
            bgcolor=SURFACE,
            border_radius=6,
            border_side=ft.BorderSide(1, GRID),
        ),
        interactive=True,
        height=300,
        expand=True,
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
                _tile("Assets", format_chf(model.assets_minor), f"on {model.as_of}"),
                _tile("Liabilities", format_chf(model.liabilities_minor), f"on {model.as_of}"),
            ],
            wrap=True,
            spacing=12,
        ),
        ft.Text("Net worth history", size=16, weight=ft.FontWeight.W_600, color=TEXT_PRIMARY),
        ft.Container(_chart(model), padding=ft.Padding.only(right=16, top=8)),
        ft.Divider(color=GRID),
        ft.Text(
            f"Balance sheet on {model.sheet.snapshot_date}",
            size=16,
            weight=ft.FontWeight.W_600,
            color=TEXT_PRIMARY,
        ),
        _balance_table(model),
    ]
