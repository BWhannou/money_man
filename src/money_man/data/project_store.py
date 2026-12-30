"""Storage for the projects and their payments (docs/finance.md). A project's payments are
rows of ``planned_flows``: the cash projection, the budget and the forecast read them there,
once the project is decided. ``Repository`` inherits these methods."""

import sqlite3
import uuid
from collections.abc import Sequence
from datetime import date
from typing import TYPE_CHECKING

from ..engine.budget import TransactionRow
from ..engine.projects import (
    CARD,
    CONSIDERING,
    DECIDED,
    DROPPED,
    HOME,
    SPENDING,
    TRANSFER,
    HomePlan,
    Payment,
    Project,
)
from .errors import RefusedChangeError

CATEGORY = "Projects"  # of the lines linked to a project
_FIELDS = "id, name, kind, status, budget_minor, home FROM projects"


class ProjectMixin:
    connection: sqlite3.Connection
    if TYPE_CHECKING:  # from LedgerMixin and TripMixin

        def list_transactions(
            self, month: str | None = None, account_id: str | None = None
        ) -> list[TransactionRow]: ...
        def _transaction(self, transaction_id: str) -> TransactionRow: ...
        def expense_category(self, name: str) -> str: ...
        def usual_category(self, t: TransactionRow) -> str | None: ...
        def sort_trips(self) -> int: ...

    def projects(self) -> list[Project]:
        rows = self.connection.execute(f"SELECT {_FIELDS} ORDER BY created_at, name").fetchall()
        return [self._project(r) for r in rows]

    def project(self, project_id: str) -> Project:
        row = self.connection.execute(f"SELECT {_FIELDS} WHERE id = ?", (project_id,)).fetchone()
        if row is None:
            raise RefusedChangeError("This project no longer exists.")
        return self._project(row)

    @staticmethod
    def _project(row: tuple) -> Project:
        project_id, name, kind, status, budget, home = row
        plan = HomePlan.from_json(home) if home else None
        return Project(project_id, name, kind, status, budget, plan)

    def _check_project(self, name: str, budget_minor: int | None, project_id: str = "") -> str:
        name = name.strip()
        if not name:
            raise RefusedChangeError("Give the project a name.")
        if budget_minor is not None and budget_minor <= 0:
            raise RefusedChangeError("The budget must be above 0, or empty.")
        if any(p.name.lower() == name.lower() and p.id != project_id for p in self.projects()):
            raise RefusedChangeError(f"There is already a project named {name}.")
        return name

    def add_project(
        self,
        name: str,
        kind: str = SPENDING,
        budget_minor: int | None = None,
        home: HomePlan | None = None,
    ) -> str:
        """A new project is being considered: it counts nowhere until it is decided."""
        name = self._check_project(name, budget_minor)
        if (kind == HOME) != (home is not None):
            raise RefusedChangeError("A home purchase needs its figures.")
        project_id = str(uuid.uuid4())
        with self.connection:
            self.connection.execute(
                "INSERT INTO projects(id, name, kind, status, budget_minor, home) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    project_id,
                    name,
                    kind,
                    CONSIDERING,
                    budget_minor,
                    home.to_json() if home else None,
                ),
            )
        return project_id

    def update_project(
        self,
        project_id: str,
        name: str,
        budget_minor: int | None = None,
        home: HomePlan | None = None,
    ) -> None:
        name = self._check_project(name, budget_minor, project_id)
        with self.connection:
            self.connection.execute(
                "UPDATE projects SET name = ?, budget_minor = ?, home = ? WHERE id = ?",
                (name, budget_minor, home.to_json() if home else None, project_id),
            )
            self.connection.execute(
                "UPDATE planned_flows SET label = ? WHERE project_id = ?", (name, project_id)
            )

    def set_project_status(self, project_id: str, status: str) -> None:
        if status not in (CONSIDERING, DECIDED, DROPPED):
            raise RefusedChangeError(f"Unknown status {status!r}.")
        if status == DECIDED and self.project(project_id).kind == HOME:
            raise RefusedChangeError("A home purchase can only be considered for now.")
        with self.connection:
            self.connection.execute(
                "UPDATE projects SET status = ? WHERE id = ?", (status, project_id)
            )

    def delete_project(self, project_id: str) -> None:
        """Its bank lines stay and go back to their usual category."""
        lines = [t for t in self.list_transactions() if t.project_id == project_id]
        with self.connection:
            for t in lines:
                self._off_project(t)
            self.connection.execute("DELETE FROM planned_flows WHERE project_id = ?", (project_id,))
            self.connection.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        if lines:
            self.sort_trips()

    # --- Bank lines ------------------------------------------------------------------------

    def _release(self, t: TransactionRow) -> None:
        """Unlink a line from its project; the payment it had taken the place of is no longer
        ticked. Its category is the caller's to set."""
        if not t.project_id:
            return
        self.connection.execute(
            "UPDATE transactions SET project_id = NULL, payment_id = NULL WHERE id = ?", (t.id,)
        )
        if t.payment_id:
            self.connection.execute(
                "UPDATE planned_flows SET paid = 0, method = '' WHERE id = ?", (t.payment_id,)
            )

    def _off_project(self, t: TransactionRow) -> None:
        self._release(t)
        self.connection.execute(
            "UPDATE transactions SET category_id = ?, trip_by_hand = 0, "
            "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (self.usual_category(t), t.id),
        )

    def set_project(
        self, transaction_id: str, project_id: str | None, payment_id: str | None = None
    ) -> None:
        """Link a line to a project, or to none. With ``payment_id`` it takes the place of that
        planned payment, which is ticked on the line's date: only the line is counted."""
        t = self._transaction(transaction_id)
        if t.transfer_id or t.excluded:
            raise RefusedChangeError("Only income or spending can be part of a project.")
        if not project_id:
            if t.project_id:
                with self.connection:
                    self._off_project(t)
                self.sort_trips()
            return
        project = self.project(project_id)
        if project.kind == HOME or project.status == CONSIDERING:
            raise RefusedChangeError(f"{project.name} is only being considered: decide it first.")
        if payment_id:
            payment = {p.id: p for p in self.project_payments(project_id)}.get(payment_id)
            if payment is None:
                raise RefusedChangeError("This payment no longer exists.")
            if payment.line_id not in (None, t.id):
                raise RefusedChangeError("This payment already has its bank line.")
            if t.signed_minor > 0:
                raise RefusedChangeError("Money received cannot be a payment of the project.")
        with self.connection:
            self._release(t)
            self.connection.execute(
                "UPDATE transactions SET project_id = ?, payment_id = ?, trip_id = NULL, "
                "trip_by_hand = 1, category_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (project_id, payment_id, self.expense_category(CATEGORY), t.id),
            )
            if payment_id:
                self.connection.execute(
                    "UPDATE planned_flows SET paid = 1, method = ?, estimated = 0, "
                    "flow_date = ? WHERE id = ?",
                    (CARD, t.transaction_date.isoformat(), payment_id),
                )

    def tick_payment(
        self, project_id: str, payment_id: str, method: str | None, today: date | None = None
    ) -> None:
        """Paid by transfer or by card (its line to be linked later); None: not paid."""
        if method not in (None, TRANSFER, CARD):
            raise RefusedChangeError(f"Unknown method {method!r}.")
        payment = {p.id: p for p in self.project_payments(project_id)}.get(payment_id)
        if payment is None:
            raise RefusedChangeError("This payment no longer exists.")
        if method and payment.day > (today or date.today()):
            raise RefusedChangeError(
                f"The payment of {payment.day} is in the future: change its date to the day it "
                "was paid, then tick it."
            )
        with self.connection:
            if payment.line_id:
                self._off_project(self._transaction(payment.line_id))
            self.connection.execute(
                "UPDATE planned_flows SET paid = ?, method = ?, estimated = ? WHERE id = ?",
                (int(bool(method)), method or "", int(not method), payment_id),
            )
        if payment.line_id:
            self.sort_trips()

    def project_lines(self) -> list[TransactionRow]:
        """The bank lines linked to a project, the latest first."""
        return [t for t in self.list_transactions() if t.project_id]

    # --- Payments --------------------------------------------------------------------------

    def project_payments(self, project_id: str) -> list[Payment]:
        return [
            Payment(r[0], date.fromisoformat(r[1]), r[2], r[3], bool(r[4]), r[5], r[6], r[7], r[8])
            for r in self.connection.execute(
                "SELECT f.id, f.flow_date, f.amount_minor, f.note, f.paid, f.method, t.id, "
                "COALESCE(t.amount_minor, 0), COALESCE(t.description, '') "
                "FROM planned_flows f LEFT JOIN transactions t ON t.payment_id = f.id "
                "WHERE f.project_id = ? ORDER BY f.flow_date, f.id",
                (project_id,),
            )
        ]

    def save_project_payments(
        self, project_id: str, payments: Sequence[Payment], today: date | None = None
    ) -> None:
        """The project's payments become these: those with an id are changed, the others
        added, the missing ones deleted. All or nothing. The line of a deleted payment stays
        on the project; how a payment was made is ``tick_payment``'s to change."""
        name = self.project(project_id).name
        today = today or date.today()
        for p in payments:
            if p.amount_minor <= 0:
                raise RefusedChangeError("The amount must be above 0.")
            if p.paid and p.day > today:
                raise RefusedChangeError(
                    f"The payment of {p.day} is in the future: change its date to the day it "
                    "was paid, then tick it."
                )
        before = {p.id: p for p in self.project_payments(project_id)}
        kept = {p.id for p in payments if p.id}
        if not kept <= set(before):
            raise RefusedChangeError("The payments have changed meanwhile: try again.")
        with self.connection:
            gone = [(i,) for i in set(before) - kept]
            self.connection.executemany(
                "UPDATE transactions SET payment_id = NULL WHERE payment_id = ?", gone
            )
            self.connection.executemany("DELETE FROM planned_flows WHERE id = ?", gone)
            for p in payments:
                if not p.id:
                    self.connection.execute(
                        "INSERT INTO planned_flows(id, flow_date, label, amount_minor, direction, "
                        "plan_id, estimated, project_id, note, paid) "
                        "VALUES (?, ?, ?, ?, 'outflow', ?, ?, ?, ?, ?)",
                        (
                            str(uuid.uuid4()),
                            p.day.isoformat(),
                            name,
                            p.amount_minor,
                            project_id,
                            int(not p.paid),
                            project_id,
                            p.note.strip(),
                            int(p.paid),
                        ),
                    )
                elif p != before[p.id]:
                    line_id = before[p.id].line_id
                    if line_id and not p.paid:
                        self._off_project(self._transaction(line_id))
                    self.connection.execute(
                        "UPDATE planned_flows SET flow_date = ?, amount_minor = ?, note = ?, "
                        "paid = ?, method = ?, estimated = ? WHERE id = ?",
                        (
                            p.day.isoformat(),
                            p.amount_minor,
                            p.note.strip(),
                            int(p.paid),
                            p.method if p.paid else "",
                            int(not p.paid),
                            p.id,
                        ),
                    )

    def project_from_plan(self, plan_id: str, today: date | None = None) -> str:
        """A planned payment (or its instalments) becomes a decided project, with the same
        dates and amounts. Payments whose date has passed count as made, as they did."""
        rows = self.connection.execute(
            "SELECT id, label, direction FROM planned_flows "
            "WHERE COALESCE(plan_id, id) = ? AND project_id IS NULL",
            (plan_id,),
        ).fetchall()
        if not rows:
            raise RefusedChangeError("This plan no longer exists.")
        if rows[0][2] != "outflow":
            raise RefusedChangeError("Only a payment out of the account can be a project.")
        name = self._check_project(rows[0][1], None)
        project_id = str(uuid.uuid4())
        day = (today or date.today()).isoformat()
        with self.connection:
            self.connection.execute(
                "INSERT INTO projects(id, name, kind, status) VALUES (?, ?, ?, ?)",
                (project_id, name, SPENDING, DECIDED),
            )
            self.connection.execute(
                "UPDATE planned_flows SET project_id = ?, plan_id = ?, label = ?, "
                "paid = (flow_date < ?) WHERE COALESCE(plan_id, id) = ? AND project_id IS NULL",
                (project_id, project_id, name, day, plan_id),
            )
        return project_id
