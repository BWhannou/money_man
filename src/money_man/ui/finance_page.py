"""Finance screen: the finance department on top of the accounting (Phase 5d): the actions
and a summary first, then one tab per slice (docs/finance.md)."""

from collections.abc import Callable
from typing import Any

import flet as ft

from ..engine.actions import Action
from ..services.actions import open_actions
from ..services.finance import finance_views
from .budget_view import budget_section
from .freedom_view import freedom_section
from .next_franc_view import next_franc_section
from .projects_view import projects_section
from .returns_view import returns_section
from .risk_view import risk_section
from .shell import AppContext, note, subheading, title_row
from .summary_view import summary_table
from .tax_view import tax_section
from .theme import FALL, GRID, PUMPKIN_DARK, TEXT_SECONDARY

TO_PLAN = "#ba7517"  # amber: an action due later
URGENT_BG = "#fcebeb"
TAB_KEY = "finance_tab"
SUMMARY = "Summary"


def go_to(ctx: AppContext, screen: str, tab: str | None = None) -> None:
    """Open a screen; on the Finance one, its ``tab`` (the summary when none is given)."""
    labels = [p[0] for p in ctx.pages]
    if screen in labels:
        if screen == "Finance":
            ctx.state.extra[TAB_KEY] = tab or SUMMARY
        ctx.show(labels.index(screen))


def action_card(ctx: AppContext, action: Action) -> ft.Control:
    colour = FALL if action.urgent else TO_PLAN
    when = "Urgent" if action.urgent else "To plan"
    place = action.tab or action.screen
    return ft.Container(
        ft.Row(
            [
                ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, color=colour, size=20),
                ft.Column(
                    [
                        ft.Text(action.title, size=14, weight=ft.FontWeight.W_600),
                        ft.Text(action.reason, size=12, color=TEXT_SECONDARY),
                        ft.Text(f"{when} · from {place}", size=11, color=colour),
                    ],
                    spacing=2,
                    expand=True,
                ),
                ft.OutlinedButton(
                    content=f"Open {place}",
                    icon=ft.Icons.ARROW_FORWARD,
                    on_click=lambda _: go_to(ctx, action.screen, action.tab),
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


def summary_section(ctx: AppContext) -> list[ft.Control]:
    views = ctx.read(lambda r: finance_views(r))
    actions = ctx.read(lambda r: open_actions(r, views=views))
    count = f"{len(actions)} now" if actions else "nothing to do now"
    controls: list[ft.Control] = [
        ft.Row([subheading("Actions"), ft.Text(f"· {count}", size=12, color=TEXT_SECONDARY)]),
        note(
            "What to do now, from your own rules and targets (the reserve, Financial "
            "Freedom, the budget). The app compares, you decide: it never picks an investment."
        ),
    ]
    controls += [action_card(ctx, a) for a in actions]
    if not actions:
        controls.append(note("Every rule is met: the cash stays above its reserve."))

    def open_tab(tab: str) -> None:
        go_to(ctx, "Finance", tab)

    controls += [ft.Container(height=6), subheading("Summary"), *summary_table(views, open_tab)]
    return controls


# Only the open tab is computed; the next slices add theirs here.
TABS: dict[str, Callable[[AppContext], list[ft.Control]]] = {
    SUMMARY: summary_section,
    "Freedom": freedom_section,
    "Budget": budget_section,
    "Returns": returns_section,
    "Risk": risk_section,
    "Tax": tax_section,
    "Next franc": next_franc_section,
    "Projects": projects_section,
}


def finance_page(ctx: AppContext) -> list[ft.Control]:
    names = list(TABS)
    chosen = ctx.state.extra.get(TAB_KEY, SUMMARY)
    if chosen not in TABS:
        chosen = SUMMARY

    def pick(e: Any) -> None:
        index = e.control.selected_index
        ctx.state.extra[TAB_KEY] = names[index if index is not None else int(e.data)]
        ctx.render()

    return [
        title_row("Finance", []),
        ft.Tabs(
            length=len(names),
            selected_index=names.index(chosen),
            on_change=pick,
            content=ft.TabBar(
                tabs=[ft.Tab(label=name) for name in names],
                scrollable=True,
                tab_alignment=ft.TabAlignment.START,
            ),
        ),
        *TABS[chosen](ctx),
    ]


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
