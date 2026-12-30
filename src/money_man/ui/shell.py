"""Application shell: navigation, database access per action, dialogs, and notifications.

The database file is opened for each read or change and closed straight after, because it lives
in a Dropbox-synced folder (see data/database.py).
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, TypeVar

import flet as ft

from ..data.database import Database
from ..data.repository import RefusedChangeError, Repository
from ..services.flows import refresh_estimated_flows
from .overview import GRID, SURFACE, TEXT_PRIMARY, TEXT_SECONDARY
from .theme import FALL

T = TypeVar("T")
ERROR_BG = FALL


@dataclass
class ViewState:
    view: int = 0
    snapshot: date | None = None  # balance sheet: date shown (None = latest)
    show_archived: bool = False
    period_end: date | None = None  # flows: period shown (None = latest)
    extra: dict[str, Any] = field(default_factory=dict)


class AppContext:
    def __init__(self, page: ft.Page, path: Path, pages: list[tuple[str, Any, Callable]]):
        self.page = page
        self.path = path
        self.pages = pages
        self.state = ViewState()
        self.body = ft.Container(expand=True, padding=ft.Padding.only(left=24, right=24, top=16))
        self.rail: ft.NavigationRail | None = None
        self.last_form: ft.AlertDialog | None = None  # the form opened most recently
        self._on_close: dict[int, Callable[[], None]] = {}  # per dialog: run once closed
        self._shown: tuple | None = None  # the screen and tabs rendered last

    # --- Data ----------------------------------------------------------------------------

    def read(self, action: Callable[[Repository], T]) -> T:
        with Database(self.path) as database:
            return action(Repository(database))

    def change(
        self,
        action: Callable[[Repository], T],
        done: str | Callable[[T], str] | None = None,
    ) -> T | None:
        """Run a change, recompute estimated flows, re-render, and report the outcome."""
        try:
            with Database(self.path) as database:
                repository = Repository(database)
                result = action(repository)
                refresh_estimated_flows(repository)
        except (RefusedChangeError, ValueError) as error:
            self.notify(str(error), error=True)
            return None
        if done is not None:
            self.notify(done if isinstance(done, str) else done(result))
        self.render()
        return result

    # --- Feedback ------------------------------------------------------------------------

    def notify(self, text: str, error: bool = False) -> None:
        self.page.show_dialog(
            ft.SnackBar(
                content=ft.Text(text, color="#ffffff"),
                bgcolor=ERROR_BG if error else TEXT_PRIMARY,
                duration=6000 if error else 4000,
            )
        )

    def confirm(self, title: str, text: str, on_yes: Callable[[], object], action: str) -> None:
        def yes(_: Any) -> None:
            self.close(dialog)
            on_yes()

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text(title),
            content=ft.Text(text),
            actions=[
                ft.TextButton(content="Cancel", on_click=lambda _: self.close(dialog)),
                ft.FilledButton(
                    content=action,
                    on_click=yes,
                    style=ft.ButtonStyle(bgcolor=ERROR_BG, color="#ffffff"),
                ),
            ],
        )
        self.page.show_dialog(dialog)

    def form(
        self,
        title: str,
        fields: list[ft.Control],
        on_save: Callable[[], bool],
        extra_actions: list[ft.Control] | None = None,
    ) -> ft.AlertDialog:
        """A modal form; ``on_save`` returns True when the form can close."""

        def save(_: Any) -> None:
            try:
                ok = on_save()
            except ValueError as error:
                self.notify(str(error), error=True)
                return
            if ok:
                self.close(dialog)

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text(title),
            content=ft.Column(fields, tight=True, spacing=12, width=420),
            actions=[
                *(extra_actions or []),
                ft.TextButton(content="Cancel", on_click=lambda _: self.close(dialog)),
                ft.FilledButton(content="Save", icon=ft.Icons.SAVE, on_click=save),
            ],
        )
        self.page.show_dialog(dialog)
        self.last_form = dialog
        return dialog

    def close(self, dialog: ft.AlertDialog) -> None:
        """Close this dialog. Not ``page.pop_dialog()``: that closes the topmost one, which is
        the confirmation snackbar once a change has been reported."""
        if dialog.open:
            dialog.open = False
            self.page.update()
        done = self._on_close.pop(id(dialog), None)
        if done is not None:
            done()

    def when_closed(self, dialog: ft.AlertDialog, done: Callable[[], None]) -> None:
        """Run ``done`` once ``dialog`` is closed (saved or cancelled)."""
        self._on_close[id(dialog)] = done

    def reopen(self, dialog: ft.AlertDialog, open_again: Callable[[], object]) -> None:
        """Close ``dialog`` for the form ``open_again`` opens instead (the same import read
        again): what was to run on closing it waits for the new form."""
        done = self._on_close.pop(id(dialog), None)
        self.close(dialog)
        before = self.last_form
        open_again()
        if done is None:
            return
        if self.last_form is not before and self.last_form is not None and self.last_form.open:
            self.when_closed(self.last_form, done)
        else:
            done()

    # --- Navigation ----------------------------------------------------------------------

    def show(self, index: int) -> None:
        self.state.view = index
        if self.rail is not None:
            self.rail.selected_index = index
        self.render()

    def _on_rail(self, e: Any) -> None:
        index = e.control.selected_index
        if index is None and str(e.data).isdigit():
            index = int(e.data)
        self.show(index or 0)

    def render(self) -> None:
        builder = self.pages[self.state.view][2]
        controls = builder(self)
        extra = self.state.extra
        shown = (self.state.view, extra.get("finance_tab"), extra.get("investments_tab"))
        if isinstance(self.body.content, ft.Column) and self._shown == shown:
            self.body.content.controls = controls  # the same list keeps where it was scrolled
        else:
            self.body.content = ft.Column(controls, scroll=ft.ScrollMode.AUTO, expand=True)
        self._shown = shown
        self.page.update()

    def layout(self) -> ft.Control:
        rail = ft.NavigationRail(
            selected_index=self.state.view,
            label_type=ft.NavigationRailLabelType.ALL,
            destinations=[
                ft.NavigationRailDestination(icon=icon, label=label)
                for label, icon, _ in self.pages
            ],
            on_change=self._on_rail,
            bgcolor=SURFACE,
        )
        self.rail = rail
        return ft.Row(
            [rail, ft.VerticalDivider(width=1, color=GRID), self.body],
            expand=True,
            vertical_alignment=ft.CrossAxisAlignment.START,
        )


# --- Small shared widgets ----------------------------------------------------------------


def heading(text: str) -> ft.Text:
    return ft.Text(text, size=22, weight=ft.FontWeight.W_600, color=TEXT_PRIMARY)


def title_row(title: str, actions: list[ft.Control], width: int | None = None) -> ft.Row:
    """Every screen's first line: its title, and on the right its actions. At most one main
    action (``main_action``, filled), one other (``other_action``, outlined); the rarer ones
    go in the menu (``more_menu``)."""
    return ft.Row(
        [heading(title), ft.Container(expand=True), *actions],
        spacing=8,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        width=width,
    )


def main_action(label: str, icon: Any, on_click: Callable[[Any], Any], **kw: Any) -> ft.Control:
    return ft.FilledButton(content=label, icon=icon, on_click=on_click, **kw)


def other_action(label: str, icon: Any, on_click: Callable[[Any], Any], **kw: Any) -> ft.Control:
    return ft.OutlinedButton(content=label, icon=icon, on_click=on_click, **kw)


def more_menu(items: list[tuple[str, Any, Callable[[Any], Any]]]) -> ft.Control:
    """The screen's rarer actions, behind the three dots."""
    return ft.PopupMenuButton(
        items=[ft.PopupMenuItem(content=t, icon=i, on_click=f) for t, i, f in items],
        icon=ft.Icons.MORE_VERT,
        tooltip="More actions",
    )


def subheading(text: str) -> ft.Text:
    return ft.Text(text, size=16, weight=ft.FontWeight.W_600, color=TEXT_PRIMARY)


def note(text: str) -> ft.Text:
    return ft.Text(text, size=12, color=TEXT_SECONDARY)


def money_cell(text: str, width: int = 130, bold: bool = False, muted: bool = False) -> ft.Control:
    return ft.Container(
        ft.Text(
            text,
            text_align=ft.TextAlign.RIGHT,
            color=TEXT_SECONDARY if muted else TEXT_PRIMARY,
            weight=ft.FontWeight.W_600 if bold else None,
        ),
        width=width,
        alignment=ft.Alignment.CENTER_RIGHT,
    )


def text_field(
    label: str, value: str = "", width: int | None = None, **kwargs: Any
) -> ft.TextField:
    return ft.TextField(label=label, value=value, width=width, dense=True, **kwargs)


def dropdown(
    label: str, options: list[tuple[str, str]], value: str | None = None, width: int | None = None
) -> ft.Dropdown:
    return ft.Dropdown(
        label=label,
        value=value,
        width=width,
        dense=True,
        options=[ft.DropdownOption(key=key, text=text) for key, text in options],
    )
