"""Goals: what each one measures, progress from the balance sheet, and the month the forecast
reaches a long-term goal (docs/goals.md).

Outcome metrics (from the balance sheets):
- ``net_worth``: net worth >= target;
- ``net_worth_increase``: net worth - net worth at ``period_start`` >= target;
- ``account_balance``: the account's balance >= target;
- ``account_growth``: the account's balance - its balance at ``period_start`` >= target
  (market change and money put in both count);
- ``debt_balance``: the debt's balance <= target.

Effort metrics (yearly goals only, from what was recorded), in the three roles of the cash
flow statement (docs/cash_flow.md): spending, saving, investment:
- ``invested``: investment since 1 January >= target. Without an account: the cash flow
  statement's investment. With an account: the money put into it (buys less sales, the
  standing orders paid into it; for the employee-equity account the payslip's equity-plan
  contributions and the matching shares vested; for the pillar 2 account the payslip's and
  the employer's pension contributions);
- ``saved``: the cash flow statement's saving (kept in cash and savings accounts) since
  1 January >= target;
- ``saving_rate``, ``investment_rate``: that role's share of after-tax income, each month
  >= target; ``spending_rate``: the spending's share, each month <= target;
- ``spending_cap``: spending of a category (or all spending), each month <= target;
- ``money_given``: spending of a category since 1 January >= target.

A yearly goal has a ``year``: it runs from 1 January to 31 December, and its milestones come
from the year's plan (engine/goal_plan.py). A goal without a year is long-term: judged on its
deadline and the forecast only. The value at ``period_start`` is the latest snapshot on or
before it (else the first one).

``target_minor`` is in centimes, except for the shares (``RATE_METRICS``): hundredths of a percent
(35 % = 3500).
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
    "invested": "Investment (money put in)",
    "saved": "Saving (kept in cash and savings)",
    "saving_rate": "Saving share (each month)",
    "investment_rate": "Investment share (each month)",
    "spending_rate": "Spending share (each month, at most)",
    "spending_cap": "Spending cap (each month)",
    "money_given": "Money given (a category)",
}
NEEDS_ACCOUNT = ("account_balance", "account_growth", "debt_balance")
OPTIONAL_ACCOUNT = ("invested",)
NEEDS_START = ("net_worth_increase", "account_growth")
SNAPSHOT_METRICS = (
    "net_worth",
    "net_worth_increase",
    "account_balance",
    "account_growth",
    "debt_balance",
)
FLOW_METRICS = ("invested", "saved", "money_given")  # add up from 1 January
RATE_METRICS = ("saving_rate", "investment_rate", "spending_rate")  # shares of after-tax income
RATE_ROLES = {"saving_rate": "saving", "investment_rate": "investment", "spending_rate": "spending"}
MONTHLY_METRICS = (*RATE_METRICS, "spending_cap")  # judged month by month
YEARLY_ONLY = FLOW_METRICS + MONTHLY_METRICS
NEEDS_CATEGORY = ("money_given",)  # spending_cap: a category, or all spending
AT_MOST = ("debt_balance", "spending_cap", "spending_rate")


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
    year: int | None = None  # a yearly goal (1 January - 31 December); None: long-term
    category: str | None = None  # spending_cap, money_given

    def reached(self, value: int, target: int | None = None) -> bool:
        goal = self.target_minor if target is None else target
        return value <= goal if self.metric in AT_MOST else value >= goal

    @property
    def yearly(self) -> bool:
        return self.year is not None


def yearly_goal(
    goal_id: str,
    name: str,
    metric: str,
    year: int,
    target_minor: int,
    stretch_minor: int | None = None,
    account_id: str | None = None,
    category: str | None = None,
    note: str | None = None,
) -> Goal:
    """A goal of the calendar year: start 1 January, deadline 31 December."""
    return Goal(
        goal_id,
        name,
        metric,
        account_id,
        target_minor,
        stretch_minor,
        date(year, 1, 1) if metric in NEEDS_START else None,
        date(year, 12, 31),
        note,
        year,
        category,
    )


@dataclass(frozen=True)
class GoalStatus:
    goal: Goal
    current_minor: int
    baseline_minor: int  # the value at period_start (0 when the metric has none)
    as_of: date | None

    @property
    def progress(self) -> float | None:
        """Share of the target reached (debts: not computed)."""
        if self.goal.metric in AT_MOST or self.goal.target_minor <= 0:
            return None
        return self.current_minor / self.goal.target_minor


def value_of(goal: Goal, balances: Mapping[str, int], net_worth: int, baseline: int) -> int:
    """A balance-sheet goal's metric from balances (as stored) and net worth."""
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
    """The first forecast month (YYYY-MM) at which a balance-sheet goal is reached; None if
    never."""
    if goal.metric not in SNAPSHOT_METRICS:
        return None
    for month, balances, nw in zip(result.months, result.balances, result.net_worth, strict=True):
        if goal.reached(value_of(goal, balances, nw, baseline), target):
            return month
    return None
