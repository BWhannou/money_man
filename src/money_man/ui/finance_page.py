"""Finance screen: the finance department on top of the accounting (Phase 5d). Slice 1 is
its frame and its actions; the indicators come with the next slices (docs/finance.md)."""

from typing import Any

import flet as ft

from ..engine.actions import Action
from ..services.actions import open_actions
from .budget_view import budget_section
from .freedom_view import freedom_section
from .returns_view import returns_section
from .risk_view import risk_section
from .shell import AppContext, note, subheading, title_row
from .theme import FALL, GRID, PUMPKIN_DARK, TEXT_SECONDARY

TO_PLAN = "#ba7517"  # amber: an action due later
URGENT_BG = "#fcebeb"


def go_to(ctx: AppContext, screen: str) -> None:
    labels = [p[0] for p in ctx.pages]
    if screen in labels:
        ctx.show(labels.index(screen))


def action_card(ctx: AppContext, action: Action) -> ft.Control:
    colour = FALL if action.urgent else TO_PLAN
    when = "Urgent" if action.urgent else "To plan"
    return ft.Container(
        ft.Row(
            [
                ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, color=colour, size=20),
                ft.Column(
                    [
                        ft.Text(action.title, size=14, weight=ft.FontWeight.W_600),
                        ft.Text(action.reason, size=12, color=TEXT_SECONDARY),
                        ft.Text(f"{when} · from {action.screen}", size=11, color=colour),
                    ],
                    spacing=2,
                    expand=True,
                ),
                ft.OutlinedButton(
                    content=f"Open {action.screen}",
                    icon=ft.Icons.ARROW_FORWARD,
                    on_click=lambda _, s=action.screen: go_to(ctx, s),
                ),
            ],
            spacing=12,
            vertical_alignment=ft.CrossAxisAlignment.START,
        ),
        border=ft.Border.only(
            left=ft.BorderSide(4, colour),
            top=ft.BorderSide(1, GRID),
            right=ft.BorderSide(1, GRID),
            bottom=ft.BorderSide(1, GRID),
        ),
        padding=ft.Padding.symmetric(horizontal=14, vertical=10),
        width=900,
    )


def finance_page(ctx: AppContext) -> list[ft.Control]:
    actions = ctx.read(lambda r: open_actions(r))
    count = f"{len(actions)} now" if actions else "nothing to do now"
    controls: list[ft.Control] = [
        title_row("Finance", []),
        note(
            "What to do now, from your own rules and targets (the reserve, Financial "
            "Freedom, the budget). The app compares, you decide: it never picks an investment."
        ),
        ft.Row([subheading("Actions"), ft.Text(f"· {count}", size=12, color=TEXT_SECONDARY)]),
    ]
    controls += [action_card(ctx, a) for a in actions]
    if not actions:
        controls.append(note("Every rule is met: the cash stays above its reserve."))
    controls += [
        ft.Divider(color=GRID),
        *freedom_section(ctx),
        *budget_section(ctx),
        *returns_section(ctx),
        *risk_section(ctx),
        note("More indicators (tax, the loan...) come with the next slices of Phase 5d."),
    ]
    return controls


def actions_banner(ctx: AppContext) -> list[ft.Control]:
    """The Overview's line while an action is open: the first one, and a link to Finance."""
    actions = ctx.read(lambda r: open_actions(r))
    if not actions:
        return []
    first = actions[0]
    colour = PUMPKIN_DARK if not first.urgent else "#791f1f"
    more = f"See Finance ({len(actions)} action{'s' if len(actions) > 1 else ''})"

    def open_finance(_: Any) -> None:
        go_to(ctx, "Finance")

    return [
        ft.Container(
            ft.Row(
                [
                    ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, color=colour, size=18),
                    ft.Text(first.title, size=13, color=colour, expand=True),
                    ft.TextButton(content=more, on_click=open_finance),
                ],
                spacing=10,
            ),
            bgcolor=URGENT_BG if first.urgent else "#fbe3d3",
            border_radius=8,
            padding=ft.Padding.symmetric(horizontal=12, vertical=4),
            width=900,
        )
    ]
