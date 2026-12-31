"""The trips on the Finance screen's Projects tab (docs/finance.md): those to come with their
budget, those made with what they cost, and the Travel spending without a trip."""

from collections.abc import Sequence
from typing import Any

import flet as ft

from ..engine.budget import TransactionRow
from ..services.trips import DONE, TO_COME, TripsView, TripView
from .freedom_view import WIDTH, chf, francs
from .link_field import Links, link_field
from .shell import AppContext, note
from .table_style import group_row, header_row, line_row, text_cell
from .theme import FALL, TEXT_SECONDARY

OPEN_KEY = "trips_open"  # the trips and years whose lines are shown
COLUMNS = (26, 290, 190, 95, 95, 95)  # opens, trip, dates, budget, spent, left
LINE_COLUMNS = (78, 170, 430, 90)  # date, account, text, CHF
ALONE_COLUMNS = (90, 350, 90, 240)  # date, text, CHF, its link
MAX_LINES = 100


def _opens(ctx: AppContext, key: str, row: ft.Control) -> ft.Control:
    def toggle(_: Any) -> None:
        ctx.state.extra.setdefault(OPEN_KEY, set()).symmetric_difference_update({key})
        ctx.render()

    return ft.Container(row, on_click=toggle, tooltip="Show or hide its lines", width=WIDTH)


def _arrow(is_open: bool) -> ft.Control:
    icon = ft.Icons.KEYBOARD_ARROW_DOWN if is_open else ft.Icons.KEYBOARD_ARROW_RIGHT
    return ft.Container(ft.Icon(icon, size=18, color=TEXT_SECONDARY), width=COLUMNS[0])


def _header(first: str) -> ft.Control:
    titles = ("", first, "Dates", "Budget", "Spent", "Left")
    return header_row(
        [
            text_cell(t, w, muted=True, size=12, right=i > 2)
            for i, (t, w) in enumerate(zip(titles, COLUMNS, strict=True))
        ],
        WIDTH,
    )


def _trip(ctx: AppContext, v: TripView, names: dict[str, str]) -> list[ft.Control]:
    trip, is_open = v.trip, v.trip.id in ctx.state.extra.get(OPEN_KEY, set())
    left = v.left_minor
    name = trip.name if v.stage in (DONE, TO_COME) else f"{trip.name} ({v.stage.lower()})"
    cells = [
        _arrow(is_open),
        text_cell(name, COLUMNS[1]),
        text_cell(f"{trip.start:%d.%m.%Y} to {trip.end:%d.%m.%Y}", COLUMNS[2], muted=True, size=12),
        text_cell(francs(trip.budget_minor) if trip.budget_minor else "–", COLUMNS[3], right=True),
        text_cell(francs(v.spent_minor), COLUMNS[4], right=True, bold=True),
        text_cell(
            "–" if left is None else francs(left),
            COLUMNS[5],
            right=True,
            color=FALL if left is not None and left < 0 else None,
        ),
    ]
    found = [_opens(ctx, trip.id, line_row(cells, WIDTH))]
    if is_open:
        found += [_line(t, names) for t in v.lines] or [note("No line linked to it yet.")]
    return found


def _line(t: TransactionRow, names: dict[str, str]) -> ft.Control:
    """A payment, or with a minus a repayment."""
    cells = (f"{t.transaction_date:%d.%m.%Y}", names.get(t.account_id, "?"), t.description)
    return line_row(
        [
            *(
                text_cell(c, w, muted=True, size=12)
                for c, w in zip(cells, LINE_COLUMNS, strict=False)
            ),
            text_cell(francs(-t.signed_minor), LINE_COLUMNS[3], right=True, size=12),
        ],
        WIDTH,
        indent=34,
    )


def _alone(
    ctx: AppContext, year: int, lines: Sequence[TransactionRow], links: Links
) -> list[ft.Control]:
    key = f"alone:{year}"
    is_open = key in ctx.state.extra.get(OPEN_KEY, set())
    cells = [
        _arrow(is_open),
        text_cell("Travel without a trip", COLUMNS[1]),
        text_cell(f"{len(lines)} lines", COLUMNS[2], muted=True, size=12),
        text_cell("", COLUMNS[3]),
        text_cell(francs(-sum(t.signed_minor for t in lines)), COLUMNS[4], right=True, bold=True),
        text_cell("", COLUMNS[5]),
    ]
    found = [_opens(ctx, key, line_row(cells, WIDTH))]
    if not is_open:
        return found
    for t in lines[:MAX_LINES]:
        found.append(
            line_row(
                [
                    text_cell(f"{t.transaction_date:%d.%m.%Y}", ALONE_COLUMNS[0], size=12),
                    text_cell(t.description, ALONE_COLUMNS[1], size=12),
                    text_cell(francs(-t.signed_minor), ALONE_COLUMNS[2], right=True, size=12),
                    link_field(ctx, t, links, ALONE_COLUMNS[3]),
                ],
                WIDTH,
                indent=34,
            )
        )
    if len(lines) > MAX_LINES:
        found.append(note(f"{len(lines) - MAX_LINES} more on Transactions."))
    return found


def trips_ahead(ctx: AppContext, view: TripsView, names: dict[str, str]) -> list[ft.Control]:
    """The trips to come and under way."""
    ahead = [v for v in reversed(view.trips) if v.stage != DONE]
    if not ahead:
        return []
    found = [_header("Trips to come"), *(c for v in ahead for c in _trip(ctx, v, names))]
    for year, planned, travel in view.budgets:
        text = f"Trips of {year}: {chf(planned)} budgeted, out of {chf(travel)} for Travel."
        if planned > travel:
            text += " Raise the Travel budget (Budget, Edit amounts) or lower a trip's."
        over = planned > travel
        found.append(ft.Text(text, size=12, color=FALL if over else TEXT_SECONDARY))
    return found


def trips_done(
    ctx: AppContext, view: TripsView, names: dict[str, str], links: Links
) -> list[ft.Control]:
    """The trips made, by year, each year with its Travel spending without a trip."""
    done = [v for v in view.trips if v.stage == DONE]
    years = {v.trip.start.year for v in done} | {t.transaction_date.year for t in view.alone}
    if not years:
        return []
    found: list[ft.Control] = [_header("Trips made")]
    for year in sorted(years, reverse=True):
        trips = [v for v in done if v.trip.start.year == year]
        alone = [t for t in view.alone if t.transaction_date.year == year]
        total = sum(v.spent_minor for v in trips) - sum(t.signed_minor for t in alone)
        found.append(
            group_row(
                [
                    text_cell(str(year), sum(COLUMNS[:4]) + 3 * 8, bold=True),
                    text_cell(francs(total), COLUMNS[4], right=True, bold=True),
                ],
                WIDTH,
            )
        )
        for v in trips:
            found += _trip(ctx, v, names)
        if alone:
            found += _alone(ctx, year, alone, links)
    return found
