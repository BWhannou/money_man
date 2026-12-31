"""The trips as the Projects tab shows them (docs/finance.md): what each cost, and the Travel
spending that belongs to none."""

from dataclasses import dataclass
from datetime import date

from ..data.repository import Repository
from ..data.trip_store import TRAVEL, Trip
from ..engine.budget import TransactionRow
from .budget import budget_view, budget_years

TO_COME, UNDER_WAY, DONE = "To come", "Under way", "Done"


@dataclass(frozen=True)
class TripView:
    trip: Trip
    lines: tuple[TransactionRow, ...]  # payments and repayments, the latest first
    stage: str

    @property
    def spent_minor(self) -> int:
        return -sum(t.signed_minor for t in self.lines)

    @property
    def left_minor(self) -> int | None:
        budget = self.trip.budget_minor
        return None if budget is None else budget - self.spent_minor


@dataclass(frozen=True)
class TripsView:
    trips: tuple[TripView, ...]  # the latest first
    alone: tuple[TransactionRow, ...]  # Travel spending without a trip, the latest first
    budgets: tuple[tuple[int, int, int], ...]  # year, the trips' budgets, the Travel budget


def _stage(trip: Trip, today: date) -> str:
    return TO_COME if today < trip.start else DONE if today > trip.end else UNDER_WAY


def trips_view(repository: Repository, today: date | None = None) -> TripsView:
    today = today or date.today()
    travel = {c.id for c in repository.list_categories() if c.name.lower() == TRAVEL.lower()}
    lines: dict[str, list[TransactionRow]] = {}
    alone = []
    for t in repository.list_transactions():
        if t.transfer_id or t.excluded:
            continue
        if t.trip_id:
            lines.setdefault(t.trip_id, []).append(t)
        elif t.category_id in travel and not t.project_id:
            alone.append(t)
    trips = [
        TripView(t, tuple(lines.get(t.id, ())), _stage(t, today))
        for t in reversed(repository.list_trips())
    ]
    planned: dict[int, int] = {}
    for v in trips:
        if v.trip.budget_minor:
            year = v.trip.start.year
            planned[year] = planned.get(year, 0) + v.trip.budget_minor
    budgets = []
    for year in sorted(set(planned) & set(budget_years(repository, today))):
        view = budget_view(repository, today, year)
        line = next((x for x in view.lines if x.key in travel), None) if view else None
        if line is not None:
            budgets.append((year, planned[year], line.budget_minor))
    return TripsView(tuple(trips), tuple(alone), tuple(budgets))
