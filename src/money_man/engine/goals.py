"""Goals: progress from the balance sheet, and the month the forecast reaches them.

Metrics:
- ``net_worth``: net worth >= target;
- ``net_worth_increase``: net worth - net worth at ``period_start`` >= target;
- ``account_balance``: the account's balance >= target;
- ``account_growth``: the account's balance - its balance at ``period_start`` >= target
  (market change and money put in both count);
- ``debt_balance``: the debt's balance <= target.

The value at ``period_start`` is the latest snapshot on or before it (else the first one).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from .forecast import ForecastResult

METRICS = {
    "net_worth": "Net worth",
    "net_worth_increase": "Net worth increase",
    "account_balance": "Account balance",
    "account_growth": "Account growth",
    "debt_balance": "Debt balance (at most)",
}
NEEDS_ACCOUNT = ("account_balance", "account_growth", "debt_balance")
NEEDS_START = ("net_worth_increase", "account_growth")


@dataclass(frozen=True)
class Goal:
    id: str
    name: str
    metric: str
    account_id: str | None
    target_minor: int
    stretch_minor: int | None = None
    period_start: date | None = None
    deadline: date | None = None
    note: str | None = None

    def reached(self, value: int, target: int | None = None) -> bool:
        goal = self.target_minor if target is None else target
        return value <= goal if self.metric == "debt_balance" else value >= goal


@dataclass(frozen=True)
class GoalStatus:
    goal: Goal
    current_minor: int
    baseline_minor: int  # the value at period_start (0 when the metric has none)
    as_of: date | None

    @property
    def progress(self) -> float | None:
        """Share of the target reached (debts: not computed)."""
        if self.goal.metric == "debt_balance" or self.goal.target_minor <= 0:
            return None
        return self.current_minor / self.goal.target_minor


def value_of(goal: Goal, balances: Mapping[str, int], net_worth: int, baseline: int) -> int:
    """The goal's metric from balances (as stored) and net worth."""
    if goal.metric == "net_worth":
        return net_worth
    if goal.metric == "net_worth_increase":
        return net_worth - baseline
    balance = balances.get(goal.account_id or "", 0)
    if goal.metric == "account_growth":
        return balance - baseline
    return balance


def projected_month(
    goal: Goal, result: ForecastResult, baseline: int, target: int | None = None
) -> str | None:
    """The first forecast month (YYYY-MM) at which the goal is reached; None if never."""
    for month, balances, nw in zip(result.months, result.balances, result.net_worth, strict=True):
        if goal.reached(value_of(goal, balances, nw, baseline), target):
            return month
    return None
