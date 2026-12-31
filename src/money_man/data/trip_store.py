"""Trips: a name and two dates (docs/cash_flow.md). ``Repository`` inherits these methods.

What was paid with Revolut on a trip's dates is linked to it and counts as Travel, cash
included. Any other payment, of any account, is linked by hand (a booking paid before
leaving). A line the user settled by hand (its trip, or its category) is never moved again.
"""

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from ..engine.budget import TransactionRow
from ..engine.card_categories import CASH_WITHDRAWAL
from .errors import RefusedChangeError

TRAVEL = "Travel"


@dataclass(frozen=True)
class Trip:
    id: str
    name: str
    start: date
    end: date
    budget_minor: int | None = None  # a share of the Travel budget, not added to it


@dataclass(frozen=True)
class TripTotal:
    during_minor: int = 0  # linked by its date
    by_hand_minor: int = 0
    cash_minor: int = 0  # of both: cash withdrawn

    @property
    def total_minor(self) -> int:
        return self.during_minor + self.by_hand_minor


def trip_on(trips: list[Trip], day: date) -> Trip | None:
    return next((t for t in trips if t.start <= day <= t.end), None)


def goes_by_date(source_category: str | None, excluded: bool) -> bool:
    """A Revolut card payment, refund or cash withdrawal; not money to or from people, nor
    the plan's fee."""
    return not excluded and source_category in (None, CASH_WITHDRAWAL)


class TripMixin:
    connection: sqlite3.Connection
    if TYPE_CHECKING:  # from LedgerMixin

        def list_transactions(
            self, month: str | None = None, account_id: str | None = None
        ) -> list[TransactionRow]: ...
        def _transaction(self, transaction_id: str) -> TransactionRow: ...
        def expense_category(self, name: str) -> str: ...
        def usual_category(self, t: TransactionRow) -> str | None: ...
        def _release(self, t: TransactionRow) -> None: ...

    def list_trips(self) -> list[Trip]:
        rows = self.connection.execute(
            "SELECT id, name, start_date, end_date, budget_minor FROM trips ORDER BY start_date"
        ).fetchall()
        return [
            Trip(r[0], r[1], date.fromisoformat(r[2]), date.fromisoformat(r[3]), r[4]) for r in rows
        ]

    def _trip_checked(
        self, name: str, start: date, end: date, budget: int | None, trip_id: str | None
    ) -> str:
        name = name.strip()
        if not name:
            raise RefusedChangeError("A trip needs a name.")
        if end < start:
            raise RefusedChangeError("The trip ends before it starts.")
        if budget is not None and budget <= 0:
            raise RefusedChangeError("The budget must be above 0, or empty.")
        for t in self.list_trips():
            if t.id != trip_id and start <= t.end and end >= t.start:
                raise RefusedChangeError(f"These dates overlap {t.name} ({t.start} to {t.end}).")
        return name

    def add_trip(self, name: str, start: date, end: date, budget: int | None = None) -> str:
        name = self._trip_checked(name, start, end, budget, None)
        trip_id = str(uuid.uuid4())
        with self.connection:
            self.connection.execute(
                "INSERT INTO trips(id, name, start_date, end_date, budget_minor) "
                "VALUES (?, ?, ?, ?, ?)",
                (trip_id, name, start.isoformat(), end.isoformat(), budget),
            )
        self.sort_trips()
        return trip_id

    def update_trip(
        self, trip_id: str, name: str, start: date, end: date, budget: int | None = None
    ) -> None:
        self._trip(trip_id)
        name = self._trip_checked(name, start, end, budget, trip_id)
        with self.connection:
            self.connection.execute(
                "UPDATE trips SET name = ?, start_date = ?, end_date = ?, "
                "budget_minor = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (name, start.isoformat(), end.isoformat(), budget, trip_id),
            )
        self.sort_trips()

    def delete_trip(self, trip_id: str) -> None:
        """Its lines go back to their usual category."""
        self._trip(trip_id)
        linked = [t for t in self.list_transactions() if t.trip_id == trip_id]
        with self.connection:
            for t in linked:
                self._put_on_trip(t, None, by_hand=False)
            self.connection.execute("DELETE FROM trips WHERE id = ?", (trip_id,))

    def _trip(self, trip_id: str) -> Trip:
        for t in self.list_trips():
            if t.id == trip_id:
                return t
        raise RefusedChangeError("Unknown trip.")

    def _put_on_trip(self, t: TransactionRow, trip_id: str | None, by_hand: bool) -> None:
        category = self.expense_category(TRAVEL) if trip_id else self.usual_category(t)
        self.connection.execute(
            "UPDATE transactions SET trip_id = ?, trip_by_hand = ?, category_id = ?, "
            "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (trip_id, int(by_hand), category, t.id),
        )

    def set_trip(self, transaction_id: str, trip_id: str | None) -> None:
        """Link a line to a trip by hand (it becomes Travel), or to none."""
        t = self._transaction(transaction_id)
        if t.transfer_id or t.excluded:
            raise RefusedChangeError("Only income or spending can be part of a trip.")
        if trip_id:
            self._trip(trip_id)
        elif not (t.trip_id or t.project_id):
            return
        with self.connection:
            self._release(t)
            self._put_on_trip(t, trip_id, by_hand=True)

    def sort_trips(self) -> int:
        """Link the Revolut lines to the trip of their day, those settled by hand aside.
        Returns how many changed."""
        trips = self.list_trips()
        revolut = {
            r[0]
            for r in self.connection.execute(
                "SELECT id FROM import_batches WHERE source_format = 'revolut'"
            )
        }
        changed = 0
        with self.connection:
            for t in self.list_transactions() if revolut else []:
                if t.import_batch_id not in revolut or t.trip_by_hand or t.transfer_id:
                    continue
                if not goes_by_date(t.source_category, t.excluded):
                    continue
                trip = trip_on(trips, t.transaction_date)
                if (trip.id if trip else None) != t.trip_id:
                    self._put_on_trip(t, trip.id if trip else None, by_hand=False)
                    changed += 1
        return changed

    def trip_totals(self) -> dict[str, TripTotal]:
        totals = {t.id: TripTotal() for t in self.list_trips()}
        for t in self.list_transactions():
            if t.trip_id not in totals or t.transfer_id or t.excluded:
                continue
            spent, before = -t.signed_minor, totals[t.trip_id]
            totals[t.trip_id] = TripTotal(
                before.during_minor + (0 if t.trip_by_hand else spent),
                before.by_hand_minor + (spent if t.trip_by_hand else 0),
                before.cash_minor + (spent if t.source_category == CASH_WITHDRAWAL else 0),
            )
        return totals
