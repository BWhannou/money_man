"""The year's budget from the user's data (docs/finance.md). Typed amounts are kept in the
setting ``budget.<year>``; everything else is computed."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from ..data.repository import Repository
from ..data.trip_store import TRAVEL
from ..engine.budget_plan import (
    ADJUSTABLE,
    FIXED,
    ONE_OFF,
    BudgetLine,
    Leaves,
    default_budget,
    even_share,
    in_months,
    travel_to_date,
)
from ..engine.cash_flow_statement import PeriodInputs, add, statement
from ..engine.cash_projection import PlannedFlow
from ..engine.fixed_costs import SPENDING, TAX
from ..engine.forecast import BASELINE, forecast, scenario
from ..engine.loan import schedule
from ..models.money import round_to_minor
from ..models.month import Month
from .cash_flow import cash_flow_months, month_inputs
from .forecast import forecast_inputs

UNCATEGORIZED = "Uncategorized spending"
OTHER = "Other"  # the uncategorized spending joins this category when it exists


@dataclass(frozen=True)
class BudgetView:
    year: int
    base_first: Month  # the 12 months the budget starts from
    base_last: Month
    inflation: float
    lines: tuple[BudgetLine, ...]
    months_known: int  # complete months of the year, from January
    waiting: str | None  # what the next month needs to count; None: nothing is late
    leaves: Leaves | None  # None without a forecast

    def of(self, kind: str) -> list[BudgetLine]:
        return [line for line in self.lines if line.kind == kind]

    @property
    def everyday(self) -> BudgetLine:
        """The adjustable categories together, without the travels."""
        return total([x for x in self.of(ADJUSTABLE) if not x.by_trip], "Everyday spending")

    @property
    def over(self) -> list[BudgetLine]:
        return sorted((x for x in self.lines if x.is_over), key=lambda x: -x.over_minor)


def total(lines: list[BudgetLine], name: str = "Total", kind: str = "total") -> BudgetLine:
    return BudgetLine(
        kind,
        name,
        kind,
        sum(x.base_minor or 0 for x in lines),
        sum(x.budget_minor for x in lines),
        months_known=max((x.months_known for x in lines), default=0),
        to_date_minor=sum(x.to_date_minor for x in lines),
        spent_minor=sum(x.spent_minor for x in lines),
    )


def is_one_off(flow: PlannedFlow) -> bool:
    """A planned payment that is spending: a tax bill is taken from the income."""
    return flow.direction == "outflow" and "tax" not in flow.label.lower().split()


def budget_year(today: date) -> int:
    """This year; from December, the next one (its budget is then decided)."""
    return today.year + (today.month == 12)


def _base(year: int) -> tuple[Month, Month]:
    """December to November before the year: complete when the budget is decided in December,
    and it does not move once the year has started."""
    return Month(year - 2, 12), Month(year - 1, 11)


def budget_years(repository: Repository, today: date | None = None) -> list[int]:
    """The years to choose from: the year before the current budget, to compare what was
    planned with how it ended, then the current one. The year before is left out when the
    card statements do not go back to the start of its 12 base months."""
    year = budget_year(today or date.today())
    cards = {a.id for a in repository.list_accounts() if a.account_type == "credit_card"}
    starts = [
        start
        for account_id, periods in repository.statement_coverage().items()
        if account_id in cards
        for start, _ in periods
    ]
    if starts and min(starts) <= _base(year - 1)[0].first_day:
        return [year - 1, year]
    return [year]


def _key(year: int) -> str:
    return f"budget.{year}"


def typed_amounts(repository: Repository, year: int) -> dict[str, int]:
    stored = repository.get_setting(_key(year))
    return {k: int(v) for k, v in json.loads(stored).items()} if stored else {}


def save_amounts(repository: Repository, year: int, amounts: Mapping[str, int]) -> None:
    """The amounts typed for the year, by category id; a category
    left out takes its default."""
    if any(v < 0 for v in amounts.values()):
        raise ValueError("A budget is a positive amount.")
    repository.set_setting(
        _key(year), json.dumps(dict(amounts), sort_keys=True) if amounts else None
    )


def _card_spending(
    repository: Repository, period: PeriodInputs | None, months: list[Month]
) -> dict[str, int]:
    """The spending of the cards and Revolut by category id over ``months``, the lines of the
    projects left out: they are one-off."""
    ids = {c.name: c.id for c in repository.list_categories() if c.kind == "expense"}
    found: dict[str, int] = {}
    for name, amount in period.spending if period else ():
        key = ids.get(name) or ids.get(OTHER) or UNCATEGORIZED
        found[key] = found.get(key, 0) + amount
    if period:
        for t in repository.project_lines():
            if Month.of(t.transaction_date) in months:
                key = t.category_id or UNCATEGORIZED
                found[key] = found.get(key, 0) + t.signed_minor
    return {k: v for k, v in found.items() if v}


def _one_off(repository: Repository, months: list[Month]) -> dict[str, tuple[list[int], list[int]]]:
    """By name, what is planned and what was paid in each month. A payment counts as planned
    when it is due, unless its card or Revolut line is in: then the line counts, once."""
    found: dict[str, tuple[list[int], list[int]]] = {}
    for flow in repository.planned_flows():
        day = Month.of(flow.flow_date)
        if is_one_off(flow) and day in months:
            planned, paid = found.setdefault(flow.label, ([0] * 12, [0] * 12))
            planned[months.index(day)] += flow.amount_minor
            if not flow.on_statement:
                paid[months.index(day)] += flow.amount_minor
    names = {p.id: p.name for p in repository.projects()}
    for t in repository.project_lines():
        day = Month.of(t.transaction_date)
        if day in months:
            _, paid = found.setdefault(names[t.project_id or ""], ([0] * 12, [0] * 12))
            paid[months.index(day)] -= t.signed_minor
    return found


def _kept_for_trips(repository: Repository, year: int, counted_to: date) -> int:
    """What the trips of the year still have to spend of their budgets, the payments before
    ``counted_to`` deducted. A trip over by then keeps nothing."""
    trips = {
        t.id: t.budget_minor
        for t in repository.list_trips()
        if t.budget_minor and t.start.year == year and t.end >= counted_to
    }
    for t in repository.list_transactions() if trips else ():
        if t.trip_id in trips and t.transaction_date < counted_to:
            if not t.excluded and not t.transfer_id:
                trips[t.trip_id] += t.signed_minor
    return sum(max(0, left) for left in trips.values())


def _interest(repository: Repository, months: list[Month]) -> list[int]:
    found = [0] * len(months)
    for loan in repository.loans():
        quote = repository.fx_rate(loan.currency)
        if quote is None:
            continue
        for row in schedule(loan.terms):
            due = Month.of(row.due_date)
            if due in months and not row.deferred:
                found[months.index(due)] += round_to_minor(
                    (row.interest + row.insurance) * quote[0]
                )[0]
    return found


def _complete_months(
    repository: Repository, months: list[Month], today: date
) -> tuple[int, str | None]:
    """The months over whose statements (cards, Revolut) are in, from January; and what
    the next one that is over lacks. A purchase after the month's end shows that the file has
    all of it."""
    account_names = {a.id: a.name for a in repository.list_accounts()}
    ends = {
        account_names.get(k, k): max(end for _, end in v)
        for k, v in repository.statement_coverage().items()
    }
    if not ends:
        return 0, "no card statement is imported"
    for i, month in enumerate(months):
        if month >= Month.of(today):
            return i, None
        late = sorted((name, end) for name, end in ends.items() if end < month.last_day)
        if late:
            stops = " and ".join(f"the {name} statement stops on {end}" for name, end in late)
            return i, f"{month} does not count yet: {stops}"
    return 12, None


def _income(
    repository: Repository, months: list[Month], today: date, read: dict[Month, PeriodInputs]
) -> int | None:
    """The after-tax income expected over the year: the cash flow statement of the months
    with a payslip, the Baseline forecast for the others."""
    inputs = forecast_inputs(repository, today)
    if inputs is None or not inputs.salary_minor:
        return None
    result = forecast(inputs, scenario(repository.forecast_assumptions(), BASELINE), BASELINE)
    paid = {Month.of(s.month) for s in repository.payslips()}
    costs = [c for c in repository.fixed_costs() if c.kind == TAX]
    ahead = {
        m: result.month_totals(str(m)).income - sum(c.amount_minor for c in costs if c.due(m))
        for m in months
        if str(m) in result.months
    }
    usual = next(iter(ahead.values()), 0)  # a month between the balance sheet and its payslip
    return sum(
        statement(read.get(m) or month_inputs(repository, m)).after_tax_income_minor
        if m in paid
        else ahead.get(m, usual)
        for m in months
    )


def budget_view(
    repository: Repository, today: date | None = None, year: int | None = None
) -> BudgetView | None:
    """The budget of ``year`` (the current one by default); None without any spending in the
    12 months before the year."""
    today = today or date.today()
    year = year or budget_year(today)
    months = list(Month(year, 1).until(Month(year, 12)))
    first, last = _base(year)
    base_months = [m for m in cash_flow_months(repository) if first <= m <= last]
    if not base_months:
        return None
    base = add([month_inputs(repository, m) for m in base_months])
    inflation = scenario(repository.forecast_assumptions(), BASELINE).spending_growth
    typed = typed_amounts(repository, year)
    known, waiting = _complete_months(repository, months, today)
    done = [month_inputs(repository, m) for m in months[:known]]
    actual = add(done) if done else None

    lines: list[BudgetLine] = []

    def own_months(key: str, name: str, kind: str, before: int | None, by_month: list[int]) -> None:
        """A fixed or one-off line: what the app counts as paid is what was due."""
        due = in_months(by_month, known)
        if before or sum(by_month):
            lines.append(
                BudgetLine(
                    key, name, kind, before, sum(by_month), False, known, due, due, watched=False
                )
            )

    before = dict(base.fixed)
    groups: dict[str, list[int]] = {name: [0] * 12 for name in before}
    for cost in repository.fixed_costs():
        if cost.kind != SPENDING:
            continue
        for i, month in enumerate(months):
            if cost.due(month):
                groups.setdefault(cost.group, [0] * 12)[i] += cost.amount_minor
    for name, by_month in groups.items():
        own_months(f"fixed:{name}", name, FIXED, before.get(name, 0), by_month)
    own_months(
        "loan",
        "SCPI loan interest and insurance",
        FIXED,
        base.loan_interest_insurance_minor,
        _interest(repository, months),
    )

    card_base = _card_spending(repository, base, base_months)
    card_actual = _card_spending(repository, actual, months[:known])
    names = {c.id: c.name for c in repository.list_categories()}
    for key in {**card_base, **card_actual, **{k: 0 for k in typed if k in names}}:
        start = card_base.get(key, 0)
        budget = typed.get(key, default_budget(start, inflation))
        spent = card_actual.get(key, 0)
        by_trip = names.get(key, "").lower() == TRAVEL.lower()
        kept = 0
        if by_trip and known < 12:
            kept = _kept_for_trips(repository, year, months[known].first_day)
        lines.append(
            BudgetLine(
                key,
                names.get(key, key),
                ADJUSTABLE,
                start,
                budget,
                key in typed,
                known,
                travel_to_date(budget, spent, kept, known)
                if by_trip
                else even_share(budget, known),
                spent,
                by_trip=by_trip,
                kept_minor=kept,
            )
        )
    for label, (planned, paid) in _one_off(repository, months).items():
        lines.append(
            BudgetLine(
                f"plan:{label}",
                label,
                ONE_OFF,
                None,
                sum(planned),
                False,
                known,
                in_months(planned, known),
                in_months(paid, known),
                watched=False,
            )
        )

    lines.sort(key=lambda x: ((FIXED, ADJUSTABLE, ONE_OFF).index(x.kind), -x.budget_minor, x.name))
    income = _income(repository, months, today, dict(zip(months, done, strict=False)))
    goals = [g for g in repository.goals() if g.year == year and g.metric == "net_worth_increase"]
    leaves = (
        Leaves(income, total(lines).landing_minor, goals[0].target_minor if goals else None)
        if income is not None
        else None
    )
    return BudgetView(year, first, last, inflation, tuple(lines), known, waiting, leaves)
