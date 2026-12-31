"""Goals: what each one measures (docs/goals.md).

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
from the year's plan (engine/goal_plan.py). A goal without a year (a
long-term one, removed from the screens on 2026-12-31) can be stored but is not shown.

``target_minor`` is in centimes, except for the shares (``RATE_METRICS``): hundredths of a percent
(35 % = 3500).
"""

from dataclasses import dataclass
from datetime import date

METRICS = {
    "net_worth": "Net worth",
    "net_worth_increase": "Net worth increase",
    "account_balance": "Account balance",
    "account_growth": "Account growth",
    "debt_balance": "Debt balance (at most)",
    "invested": "Investment, in CHF",
    "investment_rate": "Investment, in % of income",
    "saved": "Saving, in CHF",
    "saving_rate": "Saving, in % of income",
    "spending_cap": "Spending, in CHF (each month, at most)",
    "spending_rate": "Spending, in % of income (at most)",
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
    year: int | None = None  # a yearly goal (1 January - 31 December); None: long-term, not shown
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
