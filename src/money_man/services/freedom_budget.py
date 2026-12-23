"""Financial Freedom with the year's budget (docs/finance.md): the same calculation as
today's pace, with the money in of each year taken from what the budget leaves instead of
from the last 12 months."""

from dataclasses import dataclass, replace
from datetime import date

from ..data.repository import Repository
from ..engine.budget_plan import ONE_OFF
from ..engine.freedom import FreedomInputs, FreedomResult, freedom, share_out
from .budget import budget_view, is_one_off
from .forecast import forecast_inputs
from .freedom import FreedomView, standing_orders


@dataclass(frozen=True)
class BudgetPlan:
    """What the budget says, before any growth: the money in follows from the assumptions."""

    year: int
    income_minor: int
    regular_minor: int  # the spending without the planned payments
    planned: dict[int, int]  # per year
    repaid: dict[int, int]  # the loan's principal per year
    orders: tuple[int, ...]  # the standing orders, per counted account

    def money_in(self, inputs: FreedomInputs) -> dict[int, int]:
        """The budget's year, then each year to retirement: the income less the spending,
        the planned payments of that year and the loan's repayments."""
        found = {}
        for year in range(self.year, inputs.retirement.year + 1):
            n = year - self.year
            found[year] = round(
                self.income_minor * (1 + inputs.salary_growth) ** n
                - self.regular_minor * (1 + inputs.inflation) ** n
                - self.planned.get(year, 0)
                - self.repaid.get(year, 0)
            )
        return found

    def apply(self, inputs: FreedomInputs) -> FreedomInputs:
        shared = {
            year: share_out(
                inputs.holdings,
                amount,
                self.orders,
                (1 + inputs.salary_growth) ** (year - self.year),
            )
            for year, amount in self.money_in(inputs).items()
        }
        return replace(inputs, money_in=shared)


@dataclass(frozen=True)
class BudgetFreedom:
    plan: BudgetPlan
    money_in: dict[int, int]  # per year, from the budget's: into the counted accounts
    after: int | None  # the first year without planned payments, when the budget has some
    result: FreedomResult  # Baseline

    @property
    def year(self) -> int:
        return self.plan.year


def _plan(repository: Repository, view: FreedomView, today: date) -> BudgetPlan | None:
    budget = budget_view(repository, today)
    inputs = forecast_inputs(repository, today)
    if budget is None or budget.leaves is None or inputs is None:
        return None
    one_off = sum(x.landing_minor for x in budget.of(ONE_OFF))
    planned: dict[int, int] = {budget.year: one_off}
    for flow in repository.planned_flows():
        if is_one_off(flow) and flow.flow_date.year > budget.year:
            planned[flow.flow_date.year] = planned.get(flow.flow_date.year, 0) + flow.amount_minor
    repaid: dict[int, int] = {}
    for month, (_, principal, _) in inputs.loan_months.items():
        repaid[int(month[:4])] = repaid.get(int(month[:4]), 0) + principal
    orders = standing_orders(repository, today)
    return BudgetPlan(
        budget.year,
        budget.leaves.income_minor,
        budget.leaves.spending_minor - one_off,
        planned,
        repaid,
        tuple(orders.get(h.id, 0) for h in view.baseline.inputs.holdings),
    )


def budget_freedom(
    repository: Repository, view: FreedomView, today: date | None = None
) -> BudgetFreedom | None:
    """None without a budget or an expected income."""
    plan = _plan(repository, view, today or date.today())
    if plan is None:
        return None
    base = view.baseline.inputs
    first = plan.year
    last = max(
        (f.flow_date.year for f in repository.planned_flows() if is_one_off(f)), default=first - 1
    )
    return BudgetFreedom(
        plan,
        plan.money_in(base),
        last + 1 if first <= last < base.target.year else None,
        freedom(plan.apply(base), view.baseline.name),
    )
