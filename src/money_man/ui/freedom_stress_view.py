"""The Freedom tab's stress test (engine/freedom_stress.py), folded until it is opened. What
is typed here is never stored."""

from collections.abc import Callable
from datetime import date
from typing import Any

import flet as ft

from ..engine.freedom import FreedomInputs
from ..engine.freedom_stress import (
    MONEY,
    RATE,
    SWITCH,
    Rebuild,
    Stress,
    StressRow,
    same,
    stress_rows,
    together,
)
from ..services.freedom import FreedomView
from ..services.freedom_budget import BudgetFreedom
from .forms import parse_amount
from .overview import tile
from .shell import AppContext, main_action, note, other_action, subheading, text_field
from .table_style import header_row, line_row, text_cell
from .theme import FALL, OK, TEXT_SECONDARY

COLUMNS = (210, 110, 130, 110, 160)
WIDTH = sum(COLUMNS) + 8 * 4 + 16


def _francs(minor: float) -> str:
    return f"{round(minor / 100):,}".replace(",", "'")


def _points(value: float) -> str:
    size = f"{abs(value) * 100:.1f}".rstrip("0").rstrip(".")
    return f"{size} point{'' if size == '1' else 's'} {'lower' if value < 0 else 'higher'}"


def _percent(value: float) -> str:
    text = f"{value * 100:.2f}".rstrip("0").rstrip(".")
    return f"{'0' if text == '-0' else text} %"


def value_text(stress: Stress, value: float) -> str:
    if stress.kind == SWITCH:
        return "until 65" if value else "stop at Freedom"
    if stress.kind == RATE:
        return _percent(round(value, 3))
    if stress.kind == MONEY:
        return _francs(value)
    if stress.key == "returns":
        return "as Forecast" if value == 0 else _points(value)
    return "as they are" if value == 1 else f"{(1 - value) * 100:.0f} % lower"


def break_text(row: StressRow) -> str:
    if row.breaks_at is None:
        return "not by itself"
    if row.breaks_at == row.stress.today:
        return "already missed"
    if row.stress.kind == SWITCH:
        return "if they stop"
    if row.stress.kind == MONEY:
        return _francs(round(row.breaks_at / 100_00) * 100_00)
    return value_text(row.stress, row.breaks_at)


def year_text(reached: date | None, inputs: FreedomInputs) -> str:
    if reached is None or reached >= inputs.retirement:
        return "not by 65"
    return "already" if reached == inputs.today else f"end {reached.year}"


def table(inputs: FreedomInputs, rebuild: Rebuild) -> list[ft.Control]:
    target = inputs.target.year
    titles = ("One at a time", "Today", "If", "Reached", f"{target} missed from")
    rows: list[ft.Control] = [
        header_row(
            [
                text_cell(t, w, muted=True, size=12, right=i > 0)
                for i, (t, w) in enumerate(zip(titles, COLUMNS, strict=True))
            ],
            WIDTH,
        )
    ]
    for row in stress_rows(inputs, rebuild):
        s = row.stress
        texts = (
            s.name,
            value_text(s, s.today),
            value_text(s, s.stressed),
            year_text(row.reached, inputs),
            break_text(row),
        )
        colours = (None, None, None, OK if row.gap_minor >= 0 else FALL, None)
        rows.append(
            line_row(
                [
                    text_cell(t, w, right=i > 0, color=c, bold=i == 4)
                    for i, (t, w, c) in enumerate(zip(texts, COLUMNS, colours, strict=True))
                ],
                WIDTH,
            )
        )
    return rows


def _rate(field: ft.TextField) -> float:
    text = (field.value or "").replace("%", "").replace(",", ".").replace("−", "-").strip()
    try:
        value = float(text)
    except ValueError:
        raise ValueError(f"{field.label}: enter a number.") from None
    if abs(value) > 50:
        raise ValueError(f"{field.label}: enter a percentage, such as 3.5.")
    return value / 100


def _money(field: ft.TextField) -> int:
    try:
        return parse_amount(field.value or "", allow_negative=False)
    except ValueError as error:
        raise ValueError(f"{field.label}: {error}") from None


def _together(
    ctx: AppContext, inputs: FreedomInputs, chosen: Callable[[], Rebuild]
) -> tuple[list[ft.Control], Callable[[], None]]:
    """The fields and their result, and what recomputes it for the path shown."""

    def number(value: float) -> str:
        return _percent(value).removesuffix(" %")

    start = {
        "returns": "0",
        "inflation": number(inputs.inflation),
        "withdrawal": number(inputs.withdrawal_rate),
        "salary": number(inputs.salary_growth),
        "spending": _francs(inputs.spending_minor),
        "avs": _francs(inputs.pension_minor),
    }
    labels = {
        "returns": "Returns, + or - points",
        "inflation": "Inflation, %",
        "withdrawal": "Withdrawal rate, %",
        "salary": "Salary growth, %",
        "spending": "Spending, CHF a year",
        "avs": "AVS, CHF a year",
    }
    fields = {key: text_field(labels[key], start[key], width=236) for key in start}
    result = ft.Row(spacing=12, wrap=True)

    def compute() -> None:
        values = {k: _rate(fields[k]) for k in ("returns", "inflation", "withdrawal", "salary")}
        if values["withdrawal"] <= 0:
            raise ValueError("The withdrawal rate must be above 0.")
        values |= {k: float(_money(fields[k])) for k in ("spending", "avs")}
        found = together(inputs, values, chosen())
        gap = found.gap_minor
        year = inputs.target.year
        colour = OK if gap >= 0 else FALL
        result.controls = [
            tile("Reached", year_text(found.reached, inputs), width=236, border=colour),
            tile(
                f"{'Ahead' if gap >= 0 else 'Short'} at the end of {year}",
                f"CHF {_francs(abs(gap))}",
                width=236,
                border=colour,
            ),
        ]

    def calculate(_: Any = None) -> None:
        try:
            compute()
        except ValueError as error:
            ctx.notify(str(error), error=True)
            return
        ctx.page.update()

    def reset(_: Any) -> None:
        for key, field in fields.items():
            field.value = start[key]
        calculate()

    for field in fields.values():
        field.on_submit = calculate
    compute()

    def again() -> None:
        try:
            compute()
        except ValueError:
            result.controls = []  # a field being typed: "Calculate" says what is wrong

    return [
        subheading("Several together"),
        ft.Container(ft.Row(list(fields.values()), spacing=12, wrap=True), width=WIDTH),
        ft.Row(
            [
                main_action("Calculate", ft.Icons.CALCULATE_OUTLINED, calculate),
                other_action("Back to today's values", ft.Icons.RESTART_ALT, reset),
            ],
            spacing=12,
        ),
        result,
    ], again


def stress_test(ctx: AppContext, view: FreedomView, budget: BudgetFreedom | None) -> ft.Control:
    inputs = view.baseline.inputs
    inside = ft.Column(visible=False, spacing=8)
    chevron = ft.Icon(ft.Icons.CHEVRON_RIGHT, size=18, color=TEXT_SECONDARY)
    state = {"budget": budget is not None, "built": False}

    def rebuild() -> Rebuild:
        return budget.plan.apply if budget and state["budget"] else same

    def build() -> None:
        rows = ft.Column(table(inputs, rebuild()), spacing=0)
        fields, again = _together(ctx, inputs, rebuild)

        def switch(e: Any) -> None:
            state["budget"] = "budget" in e.control.selected
            rows.controls = table(inputs, rebuild())
            again()
            ctx.page.update()

        controls: list[ft.Control] = []
        if budget:
            controls.append(
                ft.SegmentedButton(
                    selected=["budget"],
                    segments=[
                        ft.Segment(value="pace", label="Today's pace"),
                        ft.Segment(value="budget", label=f"{budget.year} budget"),
                    ],
                    on_change=switch,
                    show_selected_icon=False,
                )
            )
        inside.controls = [
            *controls,
            rows,
            note(
                "Baseline, one assumption moved and the others kept. The last column is how wrong "
                "it can be before the target year is missed. It does not say how likely that is. "
                "Returns stay the same when inflation moves, which is harsh: they often follow "
                "it in part."
            ),
            ft.Container(height=4),
            *fields,
            note("Only a trial: nothing here is saved or changes the Forecast and the actions."),
        ]
        state["built"] = True

    def toggle(_: Any) -> None:
        if not state["built"]:
            build()
        inside.visible = not inside.visible
        chevron.icon = ft.Icons.EXPAND_MORE if inside.visible else ft.Icons.CHEVRON_RIGHT
        ctx.page.update()

    head = ft.Container(
        ft.Row(
            [
                chevron,
                subheading("Stress test"),
                ft.Text(
                    "how wrong each assumption can be before the target is missed",
                    size=12,
                    color=TEXT_SECONDARY,
                ),
            ],
            spacing=8,
        ),
        on_click=toggle,
        ink=True,
        padding=ft.Padding.symmetric(vertical=6),
        width=WIDTH,
    )
    return ft.Column([head, inside], spacing=4)
