"""The Revolut import (every currency's file together) and the trips it sorts payments into."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import flet as ft

from ..data.repository import AccountRecord
from ..data.statement_import import Statement, read_revolut
from ..data.trip_store import Trip, TripTotal
from ..models.money import amount_text
from ..services.revolut import RevolutPreview, preview
from .forms import parse_amount, parse_date
from .overview_model import format_chf
from .shell import AppContext, dropdown, money_cell, note, text_field
from .theme import FALL, GRID, TEXT_SECONDARY

DAY = "%d.%m.%Y"


# --- Trips -----------------------------------------------------------------------------------


def trips_dialog(ctx: AppContext, editing: Trip | None = None) -> None:
    """The trips, with what each cost; add, change or delete one."""
    trips, totals = ctx.read(lambda r: (r.list_trips(), r.trip_totals()))
    opened: list[ft.AlertDialog] = []

    def again(trip: Trip | None = None) -> None:
        ctx.reopen(opened[0], lambda: trips_dialog(ctx, trip))

    name = text_field("Trip", editing.name if editing else "", 180)
    start = text_field(
        "From", f"{editing.start:{DAY}}" if editing else "", 130, hint_text="DD.MM.YYYY"
    )
    end = text_field("To", f"{editing.end:{DAY}}" if editing else "", 130, hint_text="DD.MM.YYYY")
    known = editing.budget_minor if editing else None
    budget = text_field("Budget, CHF", amount_text(known) if known else "", 130)

    def save(_: Any) -> None:
        try:
            text = (budget.value or "").strip()
            values = (
                name.value or "",
                parse_date(start.value or ""),
                parse_date(end.value or ""),
                parse_amount(text, allow_negative=False) if text else None,
            )
        except ValueError as error:
            ctx.notify(str(error), error=True)
            return

        def act(r: Any) -> bool:
            if editing:
                r.update_trip(editing.id, *values)
            else:
                r.add_trip(*values)
            return True

        if ctx.change(act, "Trip saved."):
            again()

    def delete(trip: Trip) -> None:
        def act() -> None:
            if ctx.change(lambda r: r.delete_trip(trip.id) or True, "Trip deleted."):
                again()

        ctx.confirm(
            f"Delete the trip {trip.name}?",
            "Its payments stay and go back to their usual category.",
            act,
            "Delete",
        )

    rows: list[ft.Control] = [_trip_row(t, totals[t.id], again, delete) for t in trips]
    if rows:
        rows.insert(0, _trip_head())
    dialog = ft.AlertDialog(
        modal=True,
        title=ft.Text("Trips"),
        content=ft.Column(
            [
                *(rows or [note("No trip yet.")]),
                ft.Divider(color=GRID),
                ft.Row(
                    [
                        name,
                        start,
                        end,
                        budget,
                        ft.FilledButton(
                            content="Save trip" if editing else "Add trip", on_click=save
                        ),
                    ],
                    spacing=8,
                    wrap=True,
                ),
                note(
                    "What you pay with Revolut on these dates, cash included, goes to Travel. "
                    "Link anything else, such as a booking paid before leaving, with the "
                    "Trip or project field of its line on Transactions. Lines you settled by hand "
                    "stay as they are. The budget is optional: a share of the Travel budget, for "
                    "a trip to come."
                ),
            ],
            tight=True,
            spacing=8,
            width=745,
            height=min(185 + 44 * len(rows), 520),  # short for a few trips, then scrolls
            scroll=ft.ScrollMode.AUTO,
        ),
        actions=[ft.TextButton(content="Close", on_click=lambda _: ctx.close(dialog))],
    )
    opened.append(dialog)
    ctx.page.show_dialog(dialog)
    ctx.last_form = dialog


def _trip_head() -> ft.Control:
    def head(text: str, width: int, right: bool = False) -> ft.Control:
        align = ft.TextAlign.RIGHT if right else ft.TextAlign.LEFT
        return ft.Text(text, width=width, size=12, color=TEXT_SECONDARY, text_align=align)

    return ft.Row(
        [
            head("Trip", 135),
            head("Dates", 160),
            head("On its dates", 90, True),
            head("Linked", 80, True),
            head("Total", 80, True),
            head("Budget", 75, True),
        ],
        spacing=6,
    )


def _trip_row(
    trip: Trip,
    total: TripTotal,
    edit: Callable[[Trip], None],
    delete: Callable[[Trip], None],
) -> ft.Control:
    return ft.Row(
        [
            ft.Text(trip.name, width=135, size=13, no_wrap=True, tooltip=trip.name),
            ft.Text(f"{trip.start:{DAY}} to {trip.end:{DAY}}", width=160, size=12),
            money_cell(amount_text(total.during_minor), 90, muted=True),
            money_cell(amount_text(total.by_hand_minor), 80, muted=True),
            money_cell(amount_text(total.total_minor), 80, bold=True),
            money_cell(amount_text(trip.budget_minor) if trip.budget_minor else "–", 75),
            ft.IconButton(
                ft.Icons.EDIT_OUTLINED,
                icon_size=18,
                tooltip="Change",
                on_click=lambda _: edit(trip),
            ),
            ft.IconButton(
                ft.Icons.DELETE_OUTLINE,
                icon_size=18,
                tooltip="Delete",
                on_click=lambda _: delete(trip),
            ),
        ],
        spacing=6,
    )


# --- Import ----------------------------------------------------------------------------------


def _amount_row(text: str, detail: str, amount: str, muted: bool = False) -> ft.Control:
    color = TEXT_SECONDARY if muted else None
    return ft.Row(
        [
            ft.Text(
                spans=[
                    ft.TextSpan(text, ft.TextStyle(color=color)),
                    ft.TextSpan(
                        f"  {detail}" if detail else "", ft.TextStyle(size=12, color=TEXT_SECONDARY)
                    ),
                ],
                size=13,
                expand=True,
            ),
            money_cell(amount, 110, muted=muted),
        ],
        spacing=8,
    )


def _found(p: RevolutPreview) -> list[ft.Control]:
    rows = [
        _amount_row(
            f"Travel: {t.name}",
            f"of which cash {format_chf(t.cash_minor)}" if t.cash_minor else "",
            format_chf(t.spent_minor),
        )
        for t in p.trips
    ]
    for name, amount in p.categories:
        detail = "withdrawn outside the trips" if name == "Cash" else ""
        rows.append(_amount_row(name, detail, format_chf(amount)))
    if p.to_sort_minor:
        rows.append(_amount_row("Payments to sort", "no category yet", format_chf(p.to_sort_minor)))
    if p.people_out_minor or p.people_in_minor:
        detail = f"sent {format_chf(p.people_out_minor)}, received {format_chf(p.people_in_minor)}"
        rows.append(
            _amount_row(
                "People, to sort", detail, format_chf(p.people_out_minor - p.people_in_minor)
            )
        )
    rows.append(
        _amount_row(
            "Your own money",
            f"{p.own_count} top-ups, transfers, savings",
            "not counted",
            muted=True,
        )
    )
    return rows


def revolut_dialog(
    ctx: AppContext,
    paths: list[Path],
    accounts: list[AccountRecord],
    guess: Callable[[Statement, list[AccountRecord]], str | None],
    own_name: str | None = None,
) -> None:
    """Preview the files of every currency as one account, and import them."""
    known = own_name if own_name is not None else ctx.read(lambda r: r.own_name())
    statement = read_revolut(paths, known)
    p = ctx.read(lambda r: preview(r, statement))
    account = dropdown(
        "Into account",
        [(a.id, a.name) for a in accounts],
        guess(statement, accounts) or accounts[0].id,
    )
    name = text_field("Your name on Revolut", statement.own_name or "", 300)
    opened: list[ft.AlertDialog] = []

    def again(_: Any = None) -> None:
        chosen = name.value or ""
        ctx.reopen(opened[0], lambda: revolut_dialog(ctx, paths, accounts, guess, chosen))

    def rename(_: Any) -> None:
        if (name.value or "").strip() != (statement.own_name or ""):
            again()

    name.on_submit = rename
    name.on_blur = rename

    def open_trips(_: Any) -> None:
        trips_dialog(ctx)
        if ctx.last_form is not None and ctx.last_form is not opened[0]:
            ctx.when_closed(ctx.last_form, again)

    period = statement.period
    count = f"{len(paths)} files read as one account" if len(paths) > 1 else "1 file"
    facts = [f"{count}: {', '.join(statement.currencies)}"]
    if period:
        facts.append(f"{period[0]:{DAY}} to {period[1]:{DAY}}")
    if statement.balance_minor is not None:
        facts.append(f"balance at the end {format_chf(statement.balance_minor)}")
    lines: list[ft.Control] = [note(" · ".join(facts)), *_found(p), ft.Divider(color=GRID)]
    for issue in statement.issues:
        lines.append(
            ft.Text(
                issue.message,
                size=12,
                color=TEXT_SECONDARY if issue.severity == "info" else FALL,
            )
        )
    lines += [
        ft.Container(height=6),
        name,
        note("Transfers to and from this name are your own money, not counted."),
        ft.Container(height=2),
        account,
    ]

    def save() -> bool:
        if statement.errors:
            raise ValueError("The statement has errors; nothing can be imported.")
        if (name.value or "").strip() != (statement.own_name or ""):
            again()  # sort the transfers again with this name, to be checked first
            return False
        chosen = account.value or ""
        result = ctx.change(
            lambda r: r.commit_statement(chosen, statement),
            lambda res: (
                f"Revolut: {res.inserted} new, {res.duplicates} already there, "
                f"{res.on_trips} on a trip."
            ),
        )
        return result is not None

    trips = ft.TextButton(content="Trips", icon=ft.Icons.FLIGHT_TAKEOFF, on_click=open_trips)
    opened.append(ctx.form("Import Revolut", lines, save, extra_actions=[trips]))
    content = opened[0].content
    if isinstance(content, ft.Column):
        content.width, content.spacing, content.scroll = 520, 6, ft.ScrollMode.AUTO
