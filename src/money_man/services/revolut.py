"""What a Revolut statement holds before it is imported, and the money sent to Revolut that no
statement covers yet (docs/cash_flow.md)."""

from dataclasses import dataclass

from ..data.repository import Repository
from ..data.statement_import import Statement
from ..data.trip_store import goes_by_date, trip_on
from ..engine.card_categories import (
    CASH_WITHDRAWAL,
    REVOLUT_TRANSFER,
    default_category,
)
from ..models.month import Month


@dataclass(frozen=True)
class TripPart:
    name: str
    spent_minor: int
    cash_minor: int


@dataclass(frozen=True)
class RevolutPreview:
    trips: tuple[TripPart, ...]
    categories: tuple[tuple[str, int], ...]  # spent outside the trips, the largest first
    to_sort_minor: int  # payments without a category
    people_out_minor: int  # to other people, or of unknown origin
    people_in_minor: int
    own_count: int  # rows of the user's own money, not counted


def preview(repository: Repository, statement: Statement) -> RevolutPreview:
    """How the whole file would be sorted, the rows already imported included."""
    trips = repository.list_trips()
    rules = repository.rule_specs()
    names = {c.id: c.name for c in repository.list_categories()}
    by_trip: dict[str, list[int]] = {}
    by_category: dict[str, int] = {}
    to_sort = paid = received = own = 0
    for row in statement.rows:
        spent, kind = -row.signed_minor, row.source_category
        if row.excluded:
            own += 1
            continue
        trip = trip_on(trips, row.transaction_date) if goes_by_date(kind, False) else None
        if trip:
            total = by_trip.setdefault(trip.name, [0, 0])
            total[0] += spent
            total[1] += spent if kind == CASH_WITHDRAWAL else 0
            continue
        found = repository.category_of(rules, row.description, row.counterparty, kind, True)
        name = names.get(found or "") or default_category(kind)
        if name:
            by_category[name] = by_category.get(name, 0) + spent
        elif kind == REVOLUT_TRANSFER:
            paid += max(spent, 0)
            received += max(-spent, 0)
        else:
            to_sort += spent
    return RevolutPreview(
        tuple(TripPart(n, *by_trip[n]) for n in (t.name for t in trips) if n in by_trip),
        tuple(sorted(by_category.items(), key=lambda item: -item[1])),
        to_sort,
        paid,
        received,
        own,
    )


def not_covered(repository: Repository, months: list[Month]) -> dict[Month, int]:
    """Per month, the money sent to Revolut on days no Revolut statement covers: what was
    spent from it is counted nowhere."""
    periods = repository.revolut_periods()
    found: dict[Month, int] = {}
    for day, amount in repository.sent_to_revolut():
        month = Month.of(day)
        if month in months and not any(start <= day <= end for start, end in periods):
            found[month] = found.get(month, 0) + amount
    return dict(sorted(found.items()))
