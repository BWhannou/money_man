"""Financial Freedom with the year's budget (docs/finance.md): the same calculation as
today's pace, with the money in of each year taken from what the budget leaves instead of
from the last 12 months."""

from dataclasses import dataclass, replace
from datetime import date

from ..data.repository import Repository
from ..engine.budget_plan import ONE_OFF
from ..engine.freedom import FreedomResult, freedom, share_out
from .budget import budget_view, is_one_off
from .forecast import forecast_inputs
from .freedom import FreedomView, standing_orders


@dataclass(frozen=True)
class BudgetFreedom:
    year: int  # of the budget
    money_in: dict[int, int]  # per year, from the budget's: into the counted accounts
    after: int | None  # the first year without planned payments, when the budget has some
    result: FreedomResult  # Baseline


def _money_in(repository: Repository, view: FreedomView, today: date) -> tuple[int, dict[int, int]]:
    """The budget's year, then each year to retirement: the income less the spending, the
    planned payments of that year and the loan's repayments. Income and spending grow with
    the Forecast's Baseline."""
    budget = budget_view(repository, today)
    inputs = forecast_inputs(repository, today)
    if budget is None or budget.leaves is None or inputs is None:
        return 0, {}
    first, base = budget.year, view.baseline.inputs
    one_off = sum(x.landing_minor for x in budget.of(ONE_OFF))
    regular = budget.leaves.spending_minor - one_off
    planned: dict[int, int] = {first: one_off}
    for flow in repository.planned_flows():
        if is_one_off(flow) and flow.flow_date.year > first:
            planned[flow.flow_date.year] = planned.get(flow.flow_date.year, 0) + flow.amount_minor
    repaid: dict[int, int] = {}
    for month, (_, principal, _) in inputs.loan_months.items():
        repaid[int(month[:4])] = repaid.get(int(month[:4]), 0) + principal
    found = {}
    for year in range(first, base.retirement.year + 1):
        n = year - first
        found[year] = round(
            budget.leaves.income_minor * (1 + base.salary_growth) ** n
            - regular * (1 + base.inflation) ** n
            - planned.get(year, 0)
            - repaid.get(year, 0)
        )
    return first, found


def budget_freedom(
    repository: Repository, view: FreedomView, today: date | None = None
) -> BudgetFreedom | None:
    """None without a budget or an expected income."""
    today = today or date.today()
    first, money = _money_in(repository, view, today)
    if not money:
        return None
    base = view.baseline.inputs
    orders = standing_orders(repository, today)
    fixed = [orders.get(h.id, 0) for h in base.holdings]
    shared = {
        year: share_out(base.holdings, amount, fixed, (1 + base.salary_growth) ** (year - first))
        for year, amount in money.items()
    }
    last = max(
        (f.flow_date.year for f in repository.planned_flows() if is_one_off(f)), default=first - 1
    )
    return BudgetFreedom(
        first,
        money,
        last + 1 if first <= last < base.target.year else None,
        freedom(replace(base, money_in=shared), view.baseline.name),
    )
