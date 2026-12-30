"""The "Trip or project" field of a bank line (Transactions, and the Projects tab's Travel
without a trip): links the line to a trip, a project, or one of its planned payments."""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import flet as ft

from ..data.repository import Repository
from ..data.trip_store import Trip
from ..engine.budget import TransactionRow
from ..engine.projects import DECIDED, SPENDING, Payment, Project
from .overview_model import format_chf
from .shell import AppContext, dropdown

LABEL = "Trip or project"
NOTHING = "none"
NEAR = timedelta(days=62)  # the planned payments offered: due within two months of the line


@dataclass(frozen=True)
class Links:
    trips: tuple[Trip, ...]
    projects: tuple[tuple[Project, tuple[Payment, ...]], ...]

    def __bool__(self) -> bool:
        return bool(self.trips or self.projects)


def load_links(repository: Repository) -> Links:
    """The trips, the latest first, and the projects a line can belong to."""
    linked = {t.project_id for t in repository.project_lines()}
    return Links(
        tuple(reversed(repository.list_trips())),
        tuple(
            (p, tuple(repository.project_payments(p.id)))
            for p in repository.projects()
            if p.kind == SPENDING and (p.status == DECIDED or p.id in linked)
        ),
    )


def link_options(t: TransactionRow, links: Links) -> list[tuple[str, str]]:
    options = [(NOTHING, "None")]
    options += [(f"trip:{x.id}", x.name) for x in links.trips]
    for project, payments in links.projects:
        options.append((f"project:{project.id}", f"{project.name}: not planned"))
        for p in payments:
            mine = p.id == t.payment_id
            free = not p.line_id and t.direction == "outflow"
            if mine or (free and abs(p.day - t.transaction_date) <= NEAR):
                words = f", {p.note}" if p.note else ""
                options.append(
                    (
                        f"payment:{project.id}:{p.id}",
                        f"{project.name}: {p.day:%d.%m.%Y}, {format_chf(p.amount_minor)}{words}",
                    )
                )
    return options


def link_value(t: TransactionRow) -> str:
    if t.trip_id:
        return f"trip:{t.trip_id}"
    if t.payment_id:
        return f"payment:{t.project_id}:{t.payment_id}"
    return f"project:{t.project_id}" if t.project_id else NOTHING


def link_field(ctx: AppContext, t: TransactionRow, links: Links, width: int = 170) -> ft.Control:
    if t.transfer_id or t.excluded:
        return ft.Container(width=width)
    field = dropdown(LABEL, link_options(t, links), link_value(t), width)

    def choose(e: Any) -> None:
        kind, *ids = (e.control.value or NOTHING).split(":")
        if kind == "trip":
            ctx.change(lambda r: r.set_trip(t.id, ids[0]), "Linked to the trip: counted as Travel.")
        elif kind == "payment":
            done = ctx.change(
                lambda r: r.set_project(t.id, *ids) or True,
                "This line takes the place of the planned payment: counted once.",
            )
            if done is None:
                ctx.render()
        elif kind == "project":
            ctx.change(lambda r: r.set_project(t.id, ids[0]), "Added to the project's cost.")
        elif t.project_id:
            ctx.change(lambda r: r.set_project(t.id, None), "Not part of a project.")
        else:
            ctx.change(lambda r: r.set_trip(t.id, None), "Not part of a trip.")

    field.on_select = choose
    return field
