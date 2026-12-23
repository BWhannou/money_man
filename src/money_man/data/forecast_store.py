"""Storage for the forecast: valuation method per account, assumptions, saved scenarios and
goals (``Repository`` inherits these methods; docs/forecast.md)."""

import json
import sqlite3
import uuid
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING

from ..engine.forecast import METHODS, Assumptions
from ..engine.forecast_runs import ForecastRun
from ..engine.goal_plan import Plan
from ..engine.goals import (
    METRICS,
    NEEDS_ACCOUNT,
    NEEDS_CATEGORY,
    NEEDS_START,
    OPTIONAL_ACCOUNT,
    YEARLY_ONLY,
    Goal,
)
from ..models.month import Month
from .database import Database
from .errors import RefusedChangeError

ASSUMPTIONS_KEY = "forecast.assumptions"  # the baseline assumptions, as JSON


class ForecastMixin:
    database: Database
    connection: sqlite3.Connection

    if TYPE_CHECKING:  # from PortfolioMixin

        def get_setting(self, key: str) -> str | None: ...

        def set_setting(self, key: str, value: str | None) -> None: ...

    # --- Valuation method per account --------------------------------------------------------

    def account_valuations(self) -> dict[str, tuple[str, float | None]]:
        """account id -> (method, annual rate or None) for the accounts set by hand."""
        rows = self.connection.execute(
            "SELECT account_id, method, annual_rate FROM account_valuation"
        ).fetchall()
        return {r[0]: (r[1], float(r[2]) if r[2] is not None else None) for r in rows}

    def set_account_valuation(self, account_id: str, method: str, rate: float | None) -> None:
        if method not in METHODS:
            raise RefusedChangeError(f"Unknown method {method!r}.")
        if rate is not None and not -0.5 < rate < 1:
            raise RefusedChangeError("The rate is a yearly rate between -50 % and 100 %.")
        with self.connection:
            self.connection.execute(
                "INSERT INTO account_valuation(account_id, method, annual_rate) VALUES (?, ?, ?) "
                "ON CONFLICT(account_id) DO UPDATE SET method = excluded.method, "
                "annual_rate = excluded.annual_rate, updated_at = CURRENT_TIMESTAMP",
                (account_id, method, None if rate is None else repr(rate)),
            )

    def clear_account_valuation(self, account_id: str) -> None:
        """Back to the default method of the account's type."""
        with self.connection:
            self.connection.execute(
                "DELETE FROM account_valuation WHERE account_id = ?", (account_id,)
            )

    # --- Assumptions and saved scenarios -----------------------------------------------------

    def forecast_assumptions(self) -> Assumptions:
        stored = self.get_setting(ASSUMPTIONS_KEY)
        return Assumptions.from_json(stored) if stored else Assumptions()

    def save_forecast_assumptions(self, assumptions: Assumptions) -> None:
        self.set_setting(ASSUMPTIONS_KEY, assumptions.to_json())

    def saved_scenarios(self) -> list[tuple[str, str, Assumptions]]:
        """(id, name, assumptions), by name."""
        rows = self.connection.execute(
            "SELECT id, name, assumptions FROM scenarios ORDER BY name"
        ).fetchall()
        return [(r[0], r[1], Assumptions.from_json(r[2])) for r in rows]

    def save_scenario(self, name: str, assumptions: Assumptions) -> str:
        """Save under ``name``; a scenario of the same name is replaced."""
        name = name.strip()
        if not name:
            raise RefusedChangeError("Give the scenario a name.")
        if name in ("Baseline", "Pessimistic", "Optimistic"):
            raise RefusedChangeError(f"{name!r} is a built-in scenario: choose another name.")
        found = self.connection.execute(
            "SELECT id FROM scenarios WHERE name = ?", (name,)
        ).fetchone()
        with self.connection:
            if found:
                self.connection.execute(
                    "UPDATE scenarios SET assumptions = ?, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ?",
                    (assumptions.to_json(), found[0]),
                )
                return found[0]
            scenario_id = str(uuid.uuid4())
            self.connection.execute(
                "INSERT INTO scenarios(id, name, assumptions) VALUES (?, ?, ?)",
                (scenario_id, name, assumptions.to_json()),
            )
        return scenario_id

    def delete_scenario(self, scenario_id: str) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM scenarios WHERE id = ?", (scenario_id,))

    # --- Forecast runs -------------------------------------------------------------------------

    def forecast_runs(self) -> list[ForecastRun]:
        """Every stored run, oldest balance sheet first."""
        return [
            ForecastRun.from_stored(date.fromisoformat(r[0]), date.fromisoformat(r[1]), r[2], r[3])
            for r in self.connection.execute(
                "SELECT snapshot_date, made_on, assumptions, months FROM forecast_runs "
                "ORDER BY snapshot_date"
            )
        ]

    def save_forecast_run(self, run: ForecastRun) -> None:
        """Store the run of its balance sheet, replacing one made earlier from it."""
        with self.connection:
            self.connection.execute(
                "INSERT INTO forecast_runs(id, snapshot_date, made_on, assumptions, months) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(snapshot_date) DO UPDATE SET "
                "made_on = excluded.made_on, assumptions = excluded.assumptions, "
                "months = excluded.months, updated_at = CURRENT_TIMESTAMP",
                (
                    str(uuid.uuid4()),
                    run.snapshot_date.isoformat(),
                    run.made_on.isoformat(),
                    run.assumptions.to_json(),
                    run.months_json(),
                ),
            )

    # --- Goals ---------------------------------------------------------------------------------

    def goals(self) -> list[Goal]:
        rows = self.connection.execute(
            "SELECT id, name, metric, account_id, target_minor, stretch_minor, period_start, "
            "deadline, note, year, category FROM goals "
            "ORDER BY year IS NULL, year, deadline IS NULL, deadline, name"
        ).fetchall()
        return [
            Goal(
                r[0],
                r[1],
                r[2],
                r[3],
                r[4],
                r[5],
                date.fromisoformat(r[6]) if r[6] else None,
                date.fromisoformat(r[7]) if r[7] else None,
                r[8],
                r[9],
                r[10],
            )
            for r in rows
        ]

    def save_goal(self, goal: Goal) -> str:
        """Insert, or update the goal with the same id (an empty id makes a new one). A yearly
        goal runs from 1 January to 31 December of its year."""
        if not goal.name.strip():
            raise RefusedChangeError("Give the goal a name.")
        if goal.metric not in METRICS:
            raise RefusedChangeError(f"Unknown metric {goal.metric!r}.")
        if goal.metric in NEEDS_ACCOUNT and not goal.account_id:
            raise RefusedChangeError("Choose the account.")
        if goal.metric in YEARLY_ONLY and goal.year is None:
            raise RefusedChangeError(f"{METRICS[goal.metric]} is a goal of one year: give it.")
        if goal.metric in NEEDS_CATEGORY and not (goal.category or "").strip():
            raise RefusedChangeError("Choose the category.")
        if goal.year is not None:
            goal = replace(
                goal,
                period_start=date(goal.year, 1, 1) if goal.metric in NEEDS_START else None,
                deadline=date(goal.year, 12, 31),
            )
        if goal.metric in NEEDS_START and goal.period_start is None:
            raise RefusedChangeError("Give the start of the period.")
        if goal.stretch_minor is not None and not goal.reached(
            goal.stretch_minor, goal.target_minor
        ):
            raise RefusedChangeError("The stretch target must go beyond the target.")
        account_id = goal.account_id if goal.metric in NEEDS_ACCOUNT + OPTIONAL_ACCOUNT else None
        period_start = goal.period_start if goal.metric in NEEDS_START else None
        category = (goal.category or "").strip() or None
        if goal.metric not in ("spending_cap", "money_given"):
            category = None
        goal_id = goal.id or str(uuid.uuid4())
        with self.connection:
            self.connection.execute(
                "INSERT INTO goals(id, name, metric, account_id, target_minor, stretch_minor, "
                "period_start, deadline, note, year, category) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET name = excluded.name, metric = excluded.metric, "
                "account_id = excluded.account_id, target_minor = excluded.target_minor, "
                "stretch_minor = excluded.stretch_minor, "
                "period_start = excluded.period_start, deadline = excluded.deadline, "
                "note = excluded.note, year = excluded.year, category = excluded.category",
                (
                    goal_id,
                    goal.name.strip(),
                    goal.metric,
                    account_id,
                    goal.target_minor,
                    goal.stretch_minor,
                    period_start.isoformat() if period_start else None,
                    goal.deadline.isoformat() if goal.deadline else None,
                    goal.note,
                    goal.year,
                    category,
                ),
            )
        return goal_id

    def commit_goals(self, goals: list[Goal]) -> str:
        """Save imported goals (the same goal imported again is updated); returns the backup."""
        if not goals:
            raise RefusedChangeError("No goal to import.")
        backup = str(self.database.backup("pre-goals-import"))
        for goal in goals:
            self.save_goal(goal)
        return backup

    def delete_goal(self, goal_id: str) -> None:
        """Delete a goal and its plans."""
        with self.connection:
            self.connection.execute("DELETE FROM goal_plans WHERE goal_id = ?", (goal_id,))
            self.connection.execute("DELETE FROM goals WHERE id = ?", (goal_id,))

    # --- Goal plans ----------------------------------------------------------------------------

    def goal_plans(self, year: int) -> dict[str, Plan]:
        """The plan in use of each goal of ``year``, with how many came before it."""
        # Re-plans: plans made during the year, less the first plan when the goal had none
        # before it. Plans replaced before 1 January were updates, not re-plans.
        counts: dict[str, int] = {}
        for goal_id, during, before in self.connection.execute(
            "SELECT goal_id, SUM(substr(made_on, 1, 4) >= ?), SUM(substr(made_on, 1, 4) < ?) "
            "FROM goal_plans WHERE year = ? GROUP BY goal_id",
            (str(year), str(year), year),
        ):
            counts[goal_id] = during if before else max(during - 1, 0)
        plans: dict[str, Plan] = {}
        for r in self.connection.execute(
            "SELECT goal_id, year, made_on, from_snapshot_date, start_change_minor, months, "
            "linear, reason FROM goal_plans WHERE year = ? AND active = 1",
            (year,),
        ):
            months = json.loads(r[5])
            saved = [m[2] for m in months]
            plans[r[0]] = Plan(
                goal_id=r[0],
                year=r[1],
                made_on=date.fromisoformat(r[2]),
                from_date=date.fromisoformat(r[3]),
                start_change_minor=r[4],
                months=tuple(Month.parse(m[0]) for m in months),
                shares=tuple(float(m[1]) for m in months),
                saved_path=None if any(s is None for s in saved) else tuple(saved),
                linear=bool(r[6]),
                reason=r[7],
                replans=counts.get(r[0], 0),
            )
        return plans

    def save_goal_plans(self, plans: list[Plan]) -> None:
        """Put these plans in use; the plan each goal had before is kept, inactive."""
        with self.connection:
            for plan in plans:
                self.connection.execute(
                    "UPDATE goal_plans SET active = 0 WHERE goal_id = ? AND year = ?",
                    (plan.goal_id, plan.year),
                )
                months = [
                    [
                        str(m),
                        plan.shares[i],
                        plan.saved_path[i] if plan.saved_path is not None else None,
                    ]
                    for i, m in enumerate(plan.months)
                ]
                self.connection.execute(
                    "INSERT INTO goal_plans(id, goal_id, year, made_on, from_snapshot_date, "
                    "start_change_minor, months, linear, reason) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        str(uuid.uuid4()),
                        plan.goal_id,
                        plan.year,
                        plan.made_on.isoformat(),
                        plan.from_date.isoformat(),
                        plan.start_change_minor,
                        json.dumps(months),
                        int(plan.linear),
                        plan.reason,
                    ),
                )
