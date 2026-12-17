"""The Goals screen's figures (docs/goals.md): each yearly goal's actual change since
1 January, its plan, where it stands, its landing at year end, the saved/market split and
the monthly action; and the long-term goals.

Actual values:
- balance-sheet goals: on the latest balance sheet, from the balance sheet on or before
  1 January;
- ``invested`` with an account: the money put into it up to today (trades, standing orders,
  and the payslip's, the employer's and the vesting's contributions to its account);
- ``invested`` without an account, ``saved``, ``money_given``, the shares and
  ``spending_cap``: the cash flow statement of each complete month, and of the running month
  once its payslip is in.
"""

import calendar
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date

from .data.errors import RefusedChangeError
from .data.repository import Repository
from .engine.cash_flow_statement import PeriodInputs, add, statement
from .engine.fixed_costs import CATEGORIES, SAVING
from .engine.forecast import BASELINE, OPTIMISTIC, PESSIMISTIC, ForecastResult, forecast, scenario
from .engine.goal_plan import (
    BEHIND,
    DEFAULT_TOLERANCE,
    REACHED,
    Plan,
    make_plan,
    month_text,
    status,
    straight_plan,
    year_months,
)
from .engine.goals import (
    AT_MOST,
    FLOW_METRICS,
    MONTHLY_METRICS,
    RATE_ROLES,
    SNAPSHOT_METRICS,
    Goal,
)
from .services.balances import snapshot_values
from .services.cash_flow import (
    employer_pension_minor,
    month_inputs,
    pension_account_id,
    saving_accounts,
    vested_shares,
)
from .services.forecast import GoalView, forecast_inputs, goal_views
from .ui.overview_model import format_chf

TOLERANCE_KEY = "goals.tolerance"
LEVEL_METRICS = ("net_worth", "account_balance", "debt_balance")  # followed as a level
CARD_TOTAL = "Credit card (all its categories)"  # a spending category: the card's total
PLAN_FROM_DAY = 1  # "Plan next year" from 1 December


def spending_categories(repository: Repository) -> list[str]:
    """The categories a spending goal can follow: the fixed costs' and the card's."""
    card = [c.name for c in repository.list_categories() if c.kind == "expense"]
    return [CARD_TOTAL, *sorted(set(CATEGORIES) | set(card))]


def _direction(goal: Goal) -> int:
    return -1 if goal.metric in AT_MOST else 1


def _month_end(month: str) -> date:
    year, number = int(month[:4]), int(month[5:7])
    return date(year, number, calendar.monthrange(year, number)[1])


def _previous_month(month: str) -> str:
    year, number = int(month[:4]), int(month[5:7])
    return f"{year - 1}-12" if number == 1 else f"{year}-{number - 1:02d}"


# --- What happened ------------------------------------------------------------------------------


class Actuals:
    """Everything read once for the actual values of one year's goals."""

    def __init__(self, repository: Repository, year: int, today: date) -> None:
        self.year = year
        self.today = today
        self.snapshots = snapshot_values(repository)
        self.saving_ids = saving_accounts(repository)
        self.equity_id = repository.equity_account_id()
        self.pension_id = pension_account_id(repository)
        self.trades = [
            (t.trade_date, t.cash_minor, t.account_id)
            for t in repository.list_trades()
            if t.trade_date.year == year
        ]
        self.fixed_saving = [c for c in repository.fixed_costs() if c.kind == SAVING]
        slips_of_year = [s for s in repository.payslips() if s.month.year == year]
        self.equity_contributions = [
            (s.pay_date or _month_end(s.month.isoformat()[:7]), s.equity_minor)
            for s in slips_of_year
        ]
        self.equity_contributions += [
            (d, v) for d, v in vested_shares(repository) if d.year == year
        ]
        employer = employer_pension_minor(repository)
        self.pension_contributions = [
            (s.pay_date or _month_end(s.month.isoformat()[:7]), s.pension_minor + employer)
            for s in slips_of_year
        ]
        slips = {s.month.isoformat()[:7] for s in repository.payslips()}
        running = month_text(today)
        self.months = [m for m in year_months(year) if m < running or (m == running and m in slips)]
        self.inputs: dict[str, PeriodInputs] = {m: month_inputs(repository, m) for m in self.months}

    # Balance sheets.

    @property
    def latest_day(self) -> date | None:
        return self.snapshots[-1][0] if self.snapshots else None

    def _raw(self, goal: Goal, index: int) -> int:
        _, balances, nw = self.snapshots[index]
        if goal.metric in ("net_worth", "net_worth_increase"):
            return nw
        return balances.get(goal.account_id or "", 0)

    def _index_on(self, day: date) -> int | None:
        found = [i for i, s in enumerate(self.snapshots) if s[0] <= day]
        return found[-1] if found else None

    def start_value(self, goal: Goal) -> int:
        """The balance-sheet value on or before 1 January (else the first one)."""
        index = self._index_on(date(self.year, 1, 1))
        return self._raw(goal, 0 if index is None else index)

    # Any metric, as a change since 1 January.

    def change_on(self, goal: Goal, day: date) -> int:
        if goal.metric in SNAPSHOT_METRICS:
            index = self._index_on(day)
            if index is None:
                return 0
            return self._raw(goal, index) - self.start_value(goal)
        if goal.metric == "invested" and goal.account_id:
            return self.invested_on(goal.account_id, day)
        months = self._months_to(day)
        if goal.metric == "invested":
            return sum(statement(self.inputs[m]).investment_minor for m in months)
        if goal.metric == "saved":
            return sum(statement(self.inputs[m]).saving_minor for m in months)
        if goal.metric == "money_given":
            return sum(self.spent(m, goal.category) for m in months)
        return 0

    def _months_to(self, day: date) -> list[str]:
        return [m for m in self.months if _month_end(m) <= day or m == month_text(day)]

    def not_spent_on(self, day: date) -> int:
        """Saving and investment together since 1 January: income - spending."""
        found = 0
        for m in self._months_to(day):
            s = statement(self.inputs[m])
            found += s.saving_minor + s.investment_minor
        return found

    def invested_on(self, account_id: str, day: date) -> int:
        """Money put into one account since 1 January, up to ``day``."""
        bought = sum(cash for d, cash, a in self.trades if d <= day and a == account_id)
        fixed = sum(
            c.amount_minor
            for c in self.fixed_saving
            if c.target_account_id == account_id
            for m in year_months(self.year)
            if c.due(m) and c.pay_date(m) <= day
        )
        from_pay = 0
        if account_id == self.equity_id:
            from_pay += sum(amount for d, amount in self.equity_contributions if d <= day)
        if account_id == self.pension_id:
            from_pay += sum(amount for d, amount in self.pension_contributions if d <= day)
        return bought + fixed + from_pay

    def as_of(self, goal: Goal) -> date:
        """The day the actual value is read: the latest balance sheet, or today."""
        if goal.metric in SNAPSHOT_METRICS and self.latest_day is not None:
            return self.latest_day
        return self.today

    # The cash flow statement, month by month.

    def spent(self, month: str, category: str | None) -> int:
        inputs = self.inputs[month]
        if category is None:
            return statement(inputs).spending_minor
        if category == CARD_TOTAL:
            return sum(amount for _, amount in inputs.spending)
        return dict(inputs.fixed).get(category, 0) + dict(inputs.spending).get(category, 0)

    def monthly(self, goal: Goal) -> list[tuple[str, int | None]]:
        """Each month's value: a share (hundredths of a percent) or the spending."""
        found: list[tuple[str, int | None]] = []
        for m in self.months:
            if goal.metric in RATE_ROLES:
                rate = statement(self.inputs[m]).rate(RATE_ROLES[goal.metric])
                found.append((m, None if rate is None else round(rate * 10000)))
            else:
                found.append((m, self.spent(m, goal.category)))
        return found


# --- The forecast's path ----------------------------------------------------------------------


def _forecast_path(
    goal: Goal, result: ForecastResult, opening: int, saving_ids: set[str]
) -> list[tuple[str, int]]:
    """The forecast's change of the metric since its start, at each month-end."""
    path: list[tuple[str, int]] = []
    running = 0
    for i, month in enumerate(result.months):
        if goal.metric in ("net_worth", "net_worth_increase"):
            value = result.net_worth[i] - opening
        elif goal.metric in SNAPSHOT_METRICS:
            value = result.balances[i].get(goal.account_id or "", 0) - opening
        elif goal.metric == "invested" and goal.account_id:
            e = result.monthly_audit.get((month, goal.account_id))
            if e is not None:  # transfers, and the payslip's, employer's and vesting's money
                running += e.transfers_in - e.transfers_out + e.income
            value = running
        elif goal.metric == "invested":
            running += result.investment(i, saving_ids)
            value = running
        elif goal.metric == "saved":
            running += result.saving(i, saving_ids)
            value = running
        else:
            value = 0
        path.append((month, value))
    return path


def _saved_path(result: ForecastResult) -> list[int]:
    running, path = 0, []
    for i in range(len(result.months)):
        running += result.saved(i)
        path.append(running)
    return path


def _since_year_start(path: Sequence[tuple[str, int]], year: int) -> list[tuple[str, int]]:
    """Rebase a path made before the year on its value at the end of December before."""
    before = [v for m, v in path if m < f"{year}-01"]
    base = before[-1] if before else 0
    return [(m, v - base) for m, v in path]


# --- Plans --------------------------------------------------------------------------------------


def _results(repository: Repository, year: int, today: date) -> tuple[list[ForecastResult], date]:
    inputs = forecast_inputs(repository, today)
    if inputs is None:
        raise RefusedChangeError("No balance sheet yet: the plan starts from the latest one.")
    if inputs.start.year > year:
        raise RefusedChangeError(f"The year {year} is over: there is nothing left to plan.")
    if inputs.start.year < year - 1:
        raise RefusedChangeError(
            f"The latest balance sheet ({inputs.start}) is too old to plan {year}: make the "
            "monthly update first."
        )
    base = repository.forecast_assumptions()
    years = max(2, year - inputs.start.year + 1)
    results = [
        forecast(inputs, replace(scenario(base, name), horizon_years=years), name)
        for name in (PESSIMISTIC, BASELINE, OPTIMISTIC)
    ]
    return results, inputs.start


def make_plans(
    repository: Repository,
    year: int,
    today: date | None = None,
    reason: str | None = None,
    goal_ids: Sequence[str] | None = None,
    update: bool = False,
) -> list[Plan]:
    """Plan the yearly goals of ``year`` (or only ``goal_ids``) from the latest balance sheet
    and the baseline forecast, and put the plans in use. A goal already planned keeps its
    plan unless a ``reason`` is given (a re-plan), or ``update`` before the year starts
    (the plan follows the latest balance sheet until 1 January; not counted as a re-plan)."""
    day = today or date.today()
    if update and day.year >= year:
        raise RefusedChangeError(f"{year} has started: re-plan with a reason instead.")
    goals = [g for g in repository.goals() if g.year == year]
    if goal_ids is not None:
        goals = [g for g in goals if g.id in goal_ids]
    if reason is None and not update:
        planned = repository.goal_plans(year)
        goals = [g for g in goals if g.id not in planned]
    goals = [g for g in goals if g.metric not in MONTHLY_METRICS]
    if not goals:
        return []
    results, start = _results(repository, year, day)
    baseline = results[1]
    actuals = Actuals(repository, year, day)
    plans: list[Plan] = []
    before_year = start.year < year
    for goal in goals:
        start_change = 0 if before_year else actuals.change_on(goal, start)
        if goal.metric == "money_given":
            plans.append(straight_plan(goal.id, year, day, start, start_change))
            plans[-1] = replace(plans[-1], reason=reason)
            continue
        opening = 0
        if goal.metric in SNAPSHOT_METRICS:
            index = actuals._index_on(start)
            opening = actuals._raw(goal, index) if index is not None else 0
        path = _forecast_path(goal, baseline, opening, actuals.saving_ids)
        saved = None
        if goal.metric in ("net_worth", "net_worth_increase"):
            saved_path = list(zip(baseline.months, _saved_path(baseline), strict=True))
            saved = [
                v for _, v in (_since_year_start(saved_path, year) if before_year else saved_path)
            ]
        if before_year:
            path = _since_year_start(path, year)
        plans.append(
            make_plan(
                goal.id, year, day, start, start_change, path, _direction(goal), saved, reason
            )
        )
    repository.save_goal_plans(plans)
    return plans


# --- The board ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Landing:
    low: int
    base: int
    high: int


@dataclass(frozen=True)
class QuarterLine:
    label: str  # Q1..Q4
    end: date
    expected_change: int
    actual_change: int | None  # None: not reached yet
    status: str | None


@dataclass(frozen=True)
class GoalLine:
    goal: Goal
    as_of: date
    start_value: int  # the 1 January value (level goals), else 0
    target_change: int
    actual_change: int
    plan: Plan | None
    expected_change: int | None
    status: str | None  # ahead, on track, behind, reached
    gap: int | None
    landing: Landing | None  # change since 1 January at 31 December
    saved: tuple[int, int | None] | None  # (actual, plan) for net-worth goals
    needed_this_month: int | None  # flow goals: what this month should add
    month_expected: int | None  # this month's expected change
    month_actual: int | None  # this month's change so far
    quarters: tuple[QuarterLine, ...] = ()
    months: tuple[tuple[str, int | None], ...] = ()  # monthly goals: each month's value
    year_value: int | None = None  # monthly goals: the year so far (rate, or monthly average)

    @property
    def is_level(self) -> bool:
        return self.goal.metric in LEVEL_METRICS

    def shown(self, change: int) -> int:
        """A change since 1 January as the goal is read (a level goal: the level)."""
        return self.start_value + change if self.is_level else change


@dataclass(frozen=True)
class Board:
    year: int
    today: date
    lines: list[GoalLine]
    unplanned: list[Goal]
    long_term: list[GoalView]
    plan_made_on: date | None
    plan_from: date | None
    replans: int
    reasons: list[str] = field(default_factory=list)
    tolerance: float = DEFAULT_TOLERANCE


def tolerance(repository: Repository) -> float:
    stored = repository.get_setting(TOLERANCE_KEY)
    return float(stored) if stored else DEFAULT_TOLERANCE


def board_years(today: date) -> list[int]:
    """The years the screen offers: this one, and the next one from 1 December."""
    years = [today.year]
    if today.month == 12 and today.day >= PLAN_FROM_DAY:
        years.append(today.year + 1)
    return years


def _landing(
    goal: Goal,
    actuals: Actuals,
    results: list[ForecastResult],
    start: date,
    actual_change: int,
) -> Landing | None:
    year = actuals.year
    if goal.metric == "money_given":
        done = len(actuals.months)
        if not done:
            return None
        rate = round(actual_change / done * 12)
        return Landing(rate, rate, rate)
    if start.year > year:
        return None
    opening = 0
    if goal.metric in SNAPSHOT_METRICS:
        index = actuals._index_on(start)
        opening = actuals._raw(goal, index) if index is not None else 0
    found = []
    for result in results:
        path = _forecast_path(goal, result, opening, actuals.saving_ids)
        ahead = [v for m, v in path if m <= f"{year}-12"]
        before = [v for m, v in path if m < f"{year}-01"]
        rest = (ahead[-1] if ahead else 0) - (before[-1] if before else 0)
        base = actual_change if start.year == year else 0
        found.append(base + rest)
    return Landing(*found)


def _quarters(
    goal: Goal, actuals: Actuals, plan: Plan, target_change: int, as_of: date, band: float
) -> tuple[QuarterLine, ...]:
    lines = []
    for q, month in enumerate(("03", "06", "09", "12"), start=1):
        end = _month_end(f"{actuals.year}-{month}")
        expected = plan.expected_month_end(target_change, f"{actuals.year}-{month}")
        actual = actuals.change_on(goal, end) if end <= as_of else None
        state = None
        if actual is not None:
            state = status(actual, expected, target_change, _direction(goal), band)[0]
        lines.append(QuarterLine(f"Q{q}", end, expected, actual, state))
    return tuple(lines)


def goal_board(repository: Repository, year: int, today: date | None = None) -> Board:
    day = today or date.today()
    goals = [g for g in repository.goals() if g.year == year]
    plans = repository.goal_plans(year)
    band = tolerance(repository)
    actuals = Actuals(repository, year, day)
    try:
        results, start = _results(repository, year, day)
    except RefusedChangeError:
        results, start = [], day
    lines: list[GoalLine] = []
    unplanned: list[Goal] = []
    running = month_text(day)
    for goal in goals:
        as_of = actuals.as_of(goal)
        if goal.metric in MONTHLY_METRICS:
            months = actuals.monthly(goal)
            values = [v for _, v in months if v is not None]
            year_value = None
            if goal.metric in RATE_ROLES:
                total = [actuals.inputs[m] for m in actuals.months]
                if total:
                    rate = statement(add(total)).rate(RATE_ROLES[goal.metric])
                    year_value = None if rate is None else round(rate * 10000)
            elif values:
                year_value = round(sum(values) / len(values))
            ok = year_value is not None and goal.reached(year_value)
            lines.append(
                GoalLine(
                    goal,
                    as_of,
                    0,
                    goal.target_minor,
                    year_value or 0,
                    None,
                    None,
                    (REACHED if ok else BEHIND) if year_value is not None else None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    months=tuple(months),
                    year_value=year_value,
                )
            )
            continue
        start_value = actuals.start_value(goal) if goal.metric in LEVEL_METRICS else 0
        target_change = goal.target_minor - start_value
        actual = actuals.change_on(goal, as_of)
        plan = plans.get(goal.id)
        if plan is None:
            unplanned.append(goal)
        expected = gap = None
        state: str | None = None
        quarters: tuple[QuarterLine, ...] = ()
        month_expected = month_actual = None
        if plan is not None:
            expected = plan.expected_on(target_change, as_of)
            state, gap = status(actual, expected, target_change, _direction(goal), band)
            quarters = _quarters(goal, actuals, plan, target_change, as_of, band)
            if running[:4] == str(year):
                previous_end = _month_end(_previous_month(running))
                month_expected = plan.expected_month_end(
                    target_change, running
                ) - plan.expected_month_end(target_change, _previous_month(running))
                month_actual = actual - actuals.change_on(goal, previous_end)
        if goal.reached(start_value + actual if goal.metric in LEVEL_METRICS else actual):
            state = REACHED
        landing = _landing(goal, actuals, results, start, actual) if results else None
        saved = None
        if goal.metric in ("net_worth", "net_worth_increase"):
            plan_saved = None
            if plan is not None and plan.saved_path is not None:
                # The plan's saving counts from its date; add what was saved before it.
                before = actuals.not_spent_on(plan.from_date) if plan.from_date.year == year else 0
                plan_saved = before + (plan.expected_saved(month_text(as_of)) or 0)
            saved = (actuals.not_spent_on(as_of), plan_saved)
        needed = None
        if goal.metric in FLOW_METRICS and day.year == year:
            left = 12 - day.month + 1
            needed = max(goal.target_minor - actual, 0) // left
        lines.append(
            GoalLine(
                goal,
                as_of,
                start_value,
                target_change,
                actual,
                plan,
                expected,
                state,
                gap,
                landing,
                saved,
                needed,
                month_expected,
                month_actual,
                quarters,
            )
        )
    long_term = [v for v in goal_views(repository, results) if v.status.goal.year is None]
    active = list(plans.values())
    made = min((p.made_on for p in active), default=None)
    reasons = sorted({p.reason for p in active if p.reason})
    return Board(
        year,
        day,
        lines,
        unplanned,
        long_term,
        made,
        min((p.from_date for p in active), default=None),
        max((p.replans for p in active), default=0),
        reasons,
        band,
    )


def invest_hint(repository: Repository, today: date | None = None) -> str | None:
    """This month's need of the year's ``invested`` goals, for the checklist."""
    day = today or date.today()
    board = goal_board(repository, day.year, day)
    found = [line for line in board.lines if line.goal.metric == "invested"]
    if not found:
        return None
    return "; ".join(
        f"{line.goal.name}: invest {format_chf(line.needed_this_month or 0)} this month"
        for line in found
    )
