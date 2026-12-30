"""Storage for payslips, income receipts and fixed costs (``Repository`` inherits these
methods)."""

import sqlite3
import uuid
from datetime import date
from decimal import Decimal

from ..engine.cash_projection import PlannedFlow, add_months
from ..engine.fixed_costs import (
    CATEGORIES,
    FREQUENCIES,
    KINDS,
    SAVING,
    SPENDING,
    FixedCost,
)
from ..models.month import Month, month_text
from .database import Database
from .errors import RefusedChangeError
from .income_import import IncomeReceipt
from .payslip_import import Payslip


def _day_ok(day: int) -> None:
    if not 1 <= day <= 31:
        raise RefusedChangeError("The day of the month is between 1 and 31.")


class IncomeMixin:
    database: Database
    connection: sqlite3.Connection

    def payslips(self) -> list[Payslip]:
        rows = self.connection.execute(
            "SELECT pay_month, pay_date, gross_minor, social_minor, pension_minor, tax_minor, "
            "equity_minor, other_minor, net_pay_minor, source_ref FROM payslips "
            "ORDER BY pay_month"
        ).fetchall()
        return [
            Payslip(
                Month.parse(r[0]).first_day,
                date.fromisoformat(r[1]) if r[1] else None,
                r[2],
                r[3],
                r[4],
                r[5],
                r[6],
                r[7],
                r[8],
                r[9],
            )
            for r in rows
        ]

    def commit_payslips(self, slips: list[Payslip]) -> tuple[int, str]:
        """Store payslips. A new payslip supersedes the one stored for its month; of two for
        the same month in ``slips``, the last is kept. Returns (months written, backup path)."""
        bad = [s.source_ref or str(s.month) for s in slips if s.errors]
        if bad:
            raise RefusedChangeError(f"Payslip(s) with errors: {', '.join(bad)}.")
        if not slips:
            raise RefusedChangeError("No payslip to import.")
        slips = list({s.month: s for s in slips}.values())
        backup = str(self.database.backup("pre-payslip-import"))
        with self.connection:
            self.connection.executemany(
                "INSERT INTO payslips(pay_month, pay_date, gross_minor, social_minor, "
                "pension_minor, tax_minor, equity_minor, other_minor, net_pay_minor, "
                "source_ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(pay_month) DO UPDATE SET pay_date = excluded.pay_date, "
                "gross_minor = excluded.gross_minor, social_minor = excluded.social_minor, "
                "pension_minor = excluded.pension_minor, tax_minor = excluded.tax_minor, "
                "equity_minor = excluded.equity_minor, other_minor = excluded.other_minor, "
                "net_pay_minor = excluded.net_pay_minor, source_ref = excluded.source_ref",
                [
                    (
                        month_text(s.month),
                        s.pay_date.isoformat() if s.pay_date else None,
                        s.gross_minor,
                        s.social_minor,
                        s.pension_minor,
                        s.tax_minor,
                        s.equity_minor,
                        s.other_minor,
                        s.net_pay_minor,
                        s.source_ref,
                    )
                    for s in slips
                ],
            )
        return len(slips), backup

    def delete_payslip(self, month: str) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM payslips WHERE pay_month = ?", (month,))

    def income_receipts(self, kind: str | None = None) -> list[IncomeReceipt]:
        rows = self.connection.execute(
            "SELECT id, kind, receipt_date, amount, currency, chf_minor, fx_rate, source "
            "FROM income_receipts " + ("WHERE kind = ? " if kind else "") + "ORDER BY receipt_date",
            (kind,) if kind else (),
        ).fetchall()
        return [
            IncomeReceipt(
                r[0],
                r[1],
                date.fromisoformat(r[2]),
                Decimal(r[3]),
                r[4],
                r[5],
                Decimal(r[6]) if r[6] else None,
                r[7],
            )
            for r in rows
        ]

    def commit_income_receipts(self, receipts: list[IncomeReceipt]) -> int:
        """Store receipts; one already stored (same kind, date and amount) is kept. Returns
        the number added."""
        with self.connection:
            before = self.connection.total_changes
            self.connection.executemany(
                "INSERT INTO income_receipts(id, kind, receipt_date, amount, currency, "
                "chf_minor, fx_rate, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT DO NOTHING",
                [
                    (
                        r.id,
                        r.kind,
                        r.receipt_date.isoformat(),
                        str(r.amount),
                        r.currency,
                        r.chf_minor,
                        None if r.fx_rate is None else str(r.fx_rate),
                        r.source,
                    )
                    for r in receipts
                ],
            )
            return self.connection.total_changes - before

    def delete_income_receipt(self, receipt_id: str) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM income_receipts WHERE id = ?", (receipt_id,))

    # --- Fixed costs -------------------------------------------------------------------------

    def fixed_costs(self) -> list[FixedCost]:
        rows = self.connection.execute(
            "SELECT id, name, kind, category, amount_minor, frequency, start_month, end_month, "
            "day_of_month, target_account_id FROM fixed_costs "
            "ORDER BY kind, category, name, start_month"
        ).fetchall()
        return [
            FixedCost(
                r[0],
                r[1],
                r[2],
                r[3],
                r[4],
                r[5],
                Month.parse(r[6]),
                Month.parse(r[7]) if r[7] else None,
                r[8],
                r[9],
            )
            for r in rows
        ]

    def add_fixed_cost(
        self,
        name: str,
        kind: str,
        category: str | None,
        amount_minor: int,
        frequency: str,
        start_month: Month,
        end_month: Month | None = None,
        day_of_month: int = 1,
        target_account_id: str | None = None,
    ) -> str:
        name = name.strip()
        if not name:
            raise RefusedChangeError("Give the cost a name.")
        if kind not in KINDS:
            raise RefusedChangeError(f"Unknown kind {kind!r}.")
        if kind != SPENDING:
            category = None
        elif category not in CATEGORIES:
            raise RefusedChangeError("Choose a category.")
        if frequency not in FREQUENCIES:
            raise RefusedChangeError(f"Unknown frequency {frequency!r}.")
        if amount_minor <= 0:
            raise RefusedChangeError("The amount must be positive.")
        if end_month and end_month < start_month:
            raise RefusedChangeError("The last month is before the first.")
        _day_ok(day_of_month)
        if kind != SAVING:
            target_account_id = None
        cost_id = str(uuid.uuid4())
        with self.connection:
            self.connection.execute(
                "INSERT INTO fixed_costs(id, name, kind, category, amount_minor, frequency, "
                "start_month, end_month, day_of_month, target_account_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    cost_id,
                    name,
                    kind,
                    category,
                    amount_minor,
                    frequency,
                    str(start_month),
                    str(end_month) if end_month else None,
                    day_of_month,
                    target_account_id,
                ),
            )
        return cost_id

    def _fixed_cost(self, cost_id: str) -> FixedCost:
        found = [c for c in self.fixed_costs() if c.id == cost_id]
        if not found:
            raise RefusedChangeError("Unknown fixed cost.")
        return found[0]

    def change_fixed_cost(self, cost_id: str, start: Month, amount_minor: int) -> str:
        """A new amount from ``start``: the old one stays for the months before."""
        cost = self._fixed_cost(cost_id)
        if start <= cost.start_month:
            if amount_minor <= 0:
                raise RefusedChangeError("The amount must be positive.")
            with self.connection:
                self.connection.execute(
                    "UPDATE fixed_costs SET amount_minor = ? WHERE id = ?", (amount_minor, cost_id)
                )
            return cost_id
        if cost.end_month and start > cost.end_month:
            raise RefusedChangeError(f"This cost ended in {cost.end_month}.")
        new_id = self.add_fixed_cost(
            cost.name,
            cost.kind,
            cost.category,
            amount_minor,
            cost.frequency,
            start,
            cost.end_month,
            cost.day_of_month,
            cost.target_account_id,
        )
        self.end_fixed_cost(cost_id, start - 1)
        return new_id

    def set_fixed_cost_start(self, cost_id: str, start: Month) -> None:
        """The first month it is paid. Refused if it would overlap an earlier amount of the
        same cost (a "New amount" splits a cost into consecutive lines of the same name)."""
        cost = self._fixed_cost(cost_id)
        if cost.end_month and start > cost.end_month:
            raise RefusedChangeError(
                f"It ends in {cost.end_month}: the first month must be before."
            )
        for other in self.fixed_costs():
            if other.id == cost.id or other.name != cost.name or other.kind != cost.kind:
                continue
            if other.start_month < cost.start_month and (
                other.end_month is None or other.end_month >= start
            ):
                raise RefusedChangeError(
                    f"An earlier amount of {cost.name} runs until "
                    f"{other.end_month or 'now'}: start after it, or end that one first."
                )
        with self.connection:
            self.connection.execute(
                "UPDATE fixed_costs SET start_month = ? WHERE id = ?", (str(start), cost_id)
            )

    def end_fixed_cost(self, cost_id: str, last: Month) -> None:
        cost = self._fixed_cost(cost_id)
        if last < cost.start_month:
            raise RefusedChangeError(
                f"It starts in {cost.start_month}: delete it instead of ending it."
            )
        with self.connection:
            self.connection.execute(
                "UPDATE fixed_costs SET end_month = ? WHERE id = ?", (str(last), cost_id)
            )

    def delete_fixed_cost(self, cost_id: str) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM fixed_costs WHERE id = ?", (cost_id,))

    def set_fixed_cost_day(self, cost_id: str, day_of_month: int) -> None:
        """The day of the month it is paid; for every month, past and future."""
        self._fixed_cost(cost_id)
        _day_ok(day_of_month)
        with self.connection:
            self.connection.execute(
                "UPDATE fixed_costs SET day_of_month = ? WHERE id = ?", (day_of_month, cost_id)
            )

    def set_fixed_cost_target(self, cost_id: str, account_id: str | None) -> None:
        """The account a saving is paid into (None: invested by the allocation)."""
        cost = self._fixed_cost(cost_id)
        if cost.kind != SAVING:
            raise RefusedChangeError("Only a saving is paid into an account.")
        with self.connection:
            self.connection.execute(
                "UPDATE fixed_costs SET target_account_id = ? WHERE id = ?", (account_id, cost_id)
            )

    # --- Planned payments (cash projection): one-off, or a plan of instalments -------------

    def planned_flows(self, considered: str | None = None) -> list[PlannedFlow]:
        """What counts: the planned payments, those of the decided projects, and what was
        already paid for a dropped one. ``considered``: a project to count as decided."""
        rows = self.connection.execute(
            "SELECT f.id, f.flow_date, f.label, f.amount_minor, f.direction, "
            "COALESCE(f.plan_id, f.id), f.estimated, f.project_id, f.paid, "
            "EXISTS (SELECT 1 FROM transactions t WHERE t.payment_id = f.id) "
            "FROM planned_flows f LEFT JOIN projects p ON p.id = f.project_id "
            "WHERE f.project_id IS NULL OR p.status = 'decided' OR p.id = ? "
            "OR (p.status = 'dropped' AND f.paid = 1) "
            "ORDER BY f.flow_date, f.label, f.id",
            (considered,),
        ).fetchall()
        plans: dict[str, list[tuple]] = {}
        for row in rows:
            plans.setdefault(row[5], []).append(row)
        place = {
            row[0]: (i + 1, len(members))
            for members in plans.values()
            for i, row in enumerate(members)
        }
        return [
            PlannedFlow(
                r[0],
                date.fromisoformat(r[1]),
                r[2],
                r[3],
                r[4],
                r[5],
                bool(r[6]),
                *place[r[0]],
                r[7],
                bool(r[8]),
                bool(r[9]),
            )
            for r in rows
        ]

    def add_planned_plan(
        self,
        first: date,
        label: str,
        amount_minor: int,
        direction: str,
        count: int = 1,
        every_months: int = 1,
        estimated: bool = False,
    ) -> str:
        """``count`` payments of ``amount_minor``, the first on ``first``, then every
        ``every_months`` months (a day past a month's end falls on its last day)."""
        label = label.strip()
        if not label:
            raise RefusedChangeError("Give the payment a label.")
        if amount_minor <= 0:
            raise RefusedChangeError("The amount must be positive.")
        if direction not in ("inflow", "outflow"):
            raise RefusedChangeError(f"Unknown direction {direction!r}.")
        if not 1 <= count <= 120:
            raise RefusedChangeError("The number of payments must be between 1 and 120.")
        if every_months not in (1, 3, 12):
            raise RefusedChangeError("Payments are monthly, quarterly or yearly.")
        plan_id = str(uuid.uuid4())
        rows = [
            (
                plan_id if i == 0 else str(uuid.uuid4()),
                add_months(first, i * every_months).isoformat(),
                label,
                amount_minor,
                direction,
                plan_id,
                int(estimated),
            )
            for i in range(count)
        ]
        with self.connection:
            self.connection.executemany(
                "INSERT INTO planned_flows(id, flow_date, label, amount_minor, direction, "
                "plan_id, estimated) VALUES (?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        return plan_id

    def add_planned_flow(self, day: date, label: str, amount_minor: int, direction: str) -> str:
        """A one-off payment: a plan of one."""
        return self.add_planned_plan(day, label, amount_minor, direction)

    def update_planned_flow(self, flow_id: str, day: date, amount_minor: int) -> None:
        """Change one payment's date or amount (an instalment whose schedule is known)."""
        if amount_minor <= 0:
            raise RefusedChangeError("The amount must be positive.")
        self._not_a_project("id = ?", flow_id)
        with self.connection:
            self.connection.execute(
                "UPDATE planned_flows SET flow_date = ?, amount_minor = ? WHERE id = ?",
                (day.isoformat(), amount_minor, flow_id),
            )

    def _not_a_project(self, where: str, key: str) -> None:
        """A project's payments are changed in the project only (project_store.py)."""
        if self.connection.execute(
            f"SELECT 1 FROM planned_flows WHERE {where} AND project_id IS NOT NULL", (key,)
        ).fetchone():
            raise RefusedChangeError("This payment comes from a project: change it there.")

    def set_plan_estimated(self, plan_id: str, estimated: bool) -> None:
        self._not_a_project("COALESCE(plan_id, id) = ?", plan_id)
        with self.connection:
            self.connection.execute(
                "UPDATE planned_flows SET estimated = ? WHERE COALESCE(plan_id, id) = ?",
                (int(estimated), plan_id),
            )

    def delete_planned_flow(self, flow_id: str) -> None:
        self._not_a_project("id = ?", flow_id)
        with self.connection:
            self.connection.execute("DELETE FROM planned_flows WHERE id = ?", (flow_id,))

    def delete_planned_plan(self, plan_id: str) -> None:
        self._not_a_project("COALESCE(plan_id, id) = ?", plan_id)
        with self.connection:
            self.connection.execute(
                "DELETE FROM planned_flows WHERE COALESCE(plan_id, id) = ?", (plan_id,)
            )

    def latest_balance(self, account_id: str) -> tuple[date, int] | None:
        """The account's balance in the latest snapshot that has it: (date, amount)."""
        row = self.connection.execute(
            "SELECT s.snapshot_date, e.amount_minor FROM balance_entries e "
            "JOIN balance_snapshots s ON s.id = e.snapshot_id "
            "WHERE e.account_id = ? ORDER BY s.snapshot_date DESC LIMIT 1",
            (account_id,),
        ).fetchone()
        return (date.fromisoformat(row[0]), row[1]) if row else None
