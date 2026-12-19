"""This month screen: the monthly routine as a checklist (docs/monthly_routine.md), each step
with what the app sees, a tick, and a button to the screen where it is done."""

from datetime import date
from typing import Any

import flet as ft

from ..checklist import (
    CHECK,
    DONE,
    SUGGESTED,
    TODO,
    WAITING,
    Step,
    month_checklist,
    progress,
    set_tick,
)
from ..models.month import Month
from .overview import GRID, TEXT_PRIMARY, TEXT_SECONDARY
from .shell import AppContext, dropdown, heading, note

MONTH_KEY = "checklist_month"
STATUS_LOOK = {  # icon, colour, label (the label carries the meaning, not the colour alone)
    DONE: (ft.Icons.CHECK_CIRCLE, "#1b7f3b", "Done"),
    TODO: (ft.Icons.RADIO_BUTTON_UNCHECKED, "#b3261e", "To do"),
    WAITING: (ft.Icons.SCHEDULE, "#8c8c8c", "Not due yet"),
    CHECK: (ft.Icons.CHECK_BOX_OUTLINE_BLANK, "#257de0", "Tick when done"),
    SUGGESTED: (ft.Icons.LIGHTBULB_OUTLINE, "#8a6d00", "Suggestion, not required"),
}


def _months(today: date) -> list[str]:
    """This month and the two before it (to finish a month late)."""
    return [str(Month.of(today) - k) for k in range(3)]


def checklist_page(ctx: AppContext) -> list[ft.Control]:
    today = date.today()
    months = _months(today)
    month = ctx.state.extra.get(MONTH_KEY)
    if month not in months:
        month = months[0]
    steps = ctx.read(lambda r: month_checklist(r, Month.parse(month), today))

    def choose(e: Any) -> None:
        ctx.state.extra[MONTH_KEY] = e.control.value
        ctx.render()

    picker = dropdown("Month", [(m, m) for m in months], month, 160)
    picker.on_select = choose
    done, tasks, left = progress(steps)  # a suggestion is not a task
    summary = (
        f"{done} of {tasks} done."
        + (f" {left} left now." if left else " Nothing left for now.")
        + (" Do the whole routine on the same day: the balance sheet takes that day's date.")
    )
    controls: list[ft.Control] = [
        heading("This month"),
        ft.Row(
            [picker, ft.ProgressBar(value=done / tasks if tasks else 0, width=260)],
            spacing=16,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        note(summary),
        ft.Divider(color=GRID),
    ]
    for number, step in enumerate(steps, start=1):
        controls.append(_row(ctx, month, number, step))
    controls.append(
        note(
            "Steps the app can see turn to Done by themselves; the others are ticked. A tick "
            "also closes a step the app sees as open (no SCPI distribution this quarter)."
        )
    )
    return controls


def _row(ctx: AppContext, month: str, number: int, step: Step) -> ft.Control:
    icon, colour, label = STATUS_LOOK[step.status]
    if step.ticked:
        label = "Done (ticked)"

    def tick(e: Any) -> None:
        ctx.change(lambda r: set_tick(r, Month.parse(month), step.key, bool(e.control.value)))

    box = ft.Checkbox(value=step.ticked, on_change=tick, tooltip="Mark as done")
    actions: list[ft.Control] = [box]
    labels = [p[0] for p in ctx.pages]
    if step.screen in labels:
        index = labels.index(step.screen)
        actions.append(
            ft.TextButton(
                content=f"Open {step.screen}",
                icon=ft.Icons.ARROW_FORWARD,
                on_click=lambda _, i=index: ctx.show(i),
            )
        )
    return ft.Container(
        ft.Row(
            [
                ft.Icon(icon, color=colour, size=22),
                ft.Column(
                    [
                        ft.Text(
                            f"{number}. {step.title}",
                            size=14,
                            weight=ft.FontWeight.W_600,
                            color=TEXT_PRIMARY,
                        ),
                        ft.Text(f"{label}. {step.detail}", size=12, color=TEXT_SECONDARY),
                    ],
                    spacing=2,
                    expand=True,
                ),
                ft.Row(actions, spacing=4),
            ],
            spacing=12,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding.symmetric(vertical=8, horizontal=4),
        border=ft.Border.only(bottom=ft.BorderSide(1, GRID)),
    )
