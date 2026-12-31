"""What the cards and Revolut spend: the year's budget by category, and the monthly amount the
Forecast, the Cash projection and the Goals count on (docs/finance.md, "Spending ahead").
Apart from services/budget.py, which needs the forecast for the expected income."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from ..data.repository import Repository
from ..data.trip_store import TRAVEL
from ..engine.budget_plan import (
    ADJUSTABLE,
    BudgetLine,
    default_budget,
    even_share,
    travel_to_date,
)
from ..engine.forecast import BASELINE, scenario
from ..models.month import Month
from .cash_flow import cash_flow_months
from .flows import month_summary

UNCATEGORIZED = "Uncategorized spending"
OTHER = "Other"  # the uncategorized spending joins this category when it exists
PACE_MONTHS = 3  # complete months of the year before the real spending can replace the budget


def budget_year(today: date) -> int:
    """This year; from December, the next one (its budget is then decided)."""
    return today.year + (today.month == 12)


def base_period(year: int) -> tuple[Month, Month]:
    """December to November before the year: complete when the budget is decided in December,
    and it does not move once the year has started."""
    return Month(year - 2, 12), Month(year - 1, 11)


def budget_years(repository: Repository, today: date | None = None) -> list[int]:
    """The years to choose from: the year before the current budget, to compare what was
    planned with how it ended, then the current one. The year before is left out when the
    card statements do not go back to the start of its 12 base months."""
    year = budget_year(today or date.today())
    return [year - 1, year] if _covered(repository, year - 1) else [year]


def _covered(repository: Repository, year: int) -> bool:
    """The card statements go back to the start of the year's 12 base months."""
    cards = {a.id for a in repository.list_accounts() if a.account_type == "credit_card"}
    starts = [
        start
        for account_id, periods in repository.statement_coverage().items()
        if account_id in cards
        for start, _ in periods
    ]
    return bool(starts) and min(starts) <= base_period(year)[0].first_day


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


def _card_spending(repository: Repository, months: list[Month]) -> dict[str, int]:
    """The spending of the cards and Revolut by category id over ``months``, the lines of the
    projects left out: they are one-off."""
    ids = {c.name: c.id for c in repository.list_categories() if c.kind == "expense"}
    found: dict[str, int] = {}
    for month in months:
        for line in month_summary(repository, str(month)).lines:
            if line.kind == "expense":
                key = ids.get(line.name) or ids.get(OTHER) or UNCATEGORIZED
                found[key] = found.get(key, 0) + line.actual_minor
    if months:
        for t in repository.project_lines():
            if Month.of(t.transaction_date) in months:
                key = t.category_id or UNCATEGORIZED
                found[key] = found.get(key, 0) + t.signed_minor
    return {k: v for k, v in found.items() if v}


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


def complete_months(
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


def adjustable_lines(repository: Repository, year: int, today: date) -> list[BudgetLine]:
    """The year's budget of each category of the cards and Revolut, and what is spent."""
    months = list(Month(year, 1).until(Month(year, 12)))
    first, last = base_period(year)
    base_months = [m for m in cash_flow_months(repository) if first <= m <= last]
    inflation = scenario(repository.forecast_assumptions(), BASELINE).spending_growth
    typed = typed_amounts(repository, year)
    known, _ = complete_months(repository, months, today)
    lines: list[BudgetLine] = []
    card_base = _card_spending(repository, base_months)
    card_actual = _card_spending(repository, months[:known])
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
    return lines


@dataclass(frozen=True)
class SpendingPace:
    """The monthly spending of the cards and Revolut to count on from ``year`` on."""

    year: int
    monthly_minor: int
    budget_minor: int  # a month of the budget
    months_known: int  # complete months of the year, from January

    @property
    def over_budget(self) -> bool:
        """The real spending is used, as it is above the budget."""
        return self.monthly_minor > self.budget_minor

    @property
    def text(self) -> str:
        if self.over_budget:
            return f"your spending since January {self.year}, above your budget"
        return f"your {self.year} budget"


def monthly_pace(lines: list[BudgetLine]) -> tuple[int, int, int]:
    """(to count on, budget, complete months), a month: the budget; from ``PACE_MONTHS``
    complete months, the real spending when it is above. The travels go by trip, so they are
    above only by what is spent and planned over their year's budget."""
    known = max((x.months_known for x in lines), default=0)
    budget = round(sum(x.budget_minor for x in lines) / 12)
    if known < PACE_MONTHS:
        return budget, budget, known
    everyday = sum(x.spent_minor for x in lines if not x.by_trip) / known
    travels = sum(max(x.budget_minor, x.spent_minor + x.kept_minor) for x in lines if x.by_trip)
    return max(budget, round(everyday + travels / 12)), budget, known


def spending_pace(repository: Repository, today: date | None = None) -> SpendingPace | None:
    """None without a budget to rely on: no amount typed for the year, and card statements
    that do not cover the 12 months its defaults come from."""
    day = today or date.today()
    year = budget_year(day)
    if not typed_amounts(repository, year) and not _covered(repository, year):
        return None
    lines = adjustable_lines(repository, year, day)
    if not lines:
        return None
    monthly, budget, known = monthly_pace(lines)
    return SpendingPace(year, monthly, budget, known)
