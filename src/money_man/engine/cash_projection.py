"""Cash projection of one account, day by day over 12 months (docs/cash_projection.md).

Start: the account's latest snapshot (date S, balance B). Every flow dated after S, up to
S + 12 months, is applied:

- salary: a month with a payslip, its net pay on its pay date; a later month, the latest
  payslip's net pay on the same day; in the bonus month, plus last year's extra over the
  usual (median) net pay (``find_bonus``);
- fixed costs (spending, income tax, saving) on their day of month, when due;
- the card bill: month M's card spending, debited on ``CARD_DEBIT_DAY`` of M + 1. A past
  month: its actual spending; the running month: the higher of the actual so far and the
  3-month average; a future month: the average of the last 3 complete months;
- planned payments: one-off amounts or a plan of instalments (e.g. a licence paid in 10
  monthly payments), each on its date, "(est.)" when the plan is an estimate;
- top-ups of the loan account (``project_loan_account``): the account paying the SCPI loan
  lives on the SCPI distributions; when its balance would fall below one instalment, a
  transfer from the projected account brings it back to one instalment plus the
  instalments due before the next distribution (rounded up to CHF 100).

Reserve R = one month of outflows: (fixed spending + income tax + card bills + loan-account
top-ups over the horizon) / 12; fixed saving is left out (a standing order can be stopped).

Transfers to investments (the ceiling): C = ``CEILING_FACTOR`` x R. On each projected payday
d, after the salary and the transfers already planned:
    excess = min(lowest balance from d to the next payday - C,
                 lowest balance from d to the horizon's end - R)
and if excess >= ``SWEEP_MINIMUM``, it is moved out on d, rounded down to
``SWEEP_ROUNDING``. Each month's low point then stays between R and C, and a big payment
ahead (a tax bill) holds the transfers back. Free to move = min over the days (balance - R)
after the planned transfers; negative, it is the top-up needed.
"""

import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from ..models.month import Month
from .fixed_costs import SAVING, TAX, FixedCost

HORIZON_MONTHS = 12
CARD_DEBIT_DAY = 25
CARD_AVERAGE_MONTHS = 3
CEILING_FACTOR = 1.1  # the month's low point stays at most 1.1 x the reserve
SWEEP_MINIMUM = 1000_00  # no transfer to investments below this
SWEEP_ROUNDING = 100_00  # transfers rounded down to this
BONUS_THRESHOLD = 0.10  # a month at least 10 % above the usual net pay holds a bonus


@dataclass(frozen=True)
class PlannedFlow:
    id: str
    flow_date: date
    label: str
    amount_minor: int  # positive
    direction: str  # inflow or outflow
    plan_id: str = ""  # the payments of one plan share it; a one-off is a plan of one
    estimated: bool = False  # the plan's amounts may still change
    number: int = 1  # this payment's place in its plan, from 1
    count: int = 1  # the plan's number of payments
    project_id: str | None = None  # the project it comes from (engine/projects.py)
    paid: bool = False  # ticked in its project
    on_statement: bool = False  # a card or Revolut line took its place

    @property
    def signed_minor(self) -> int:
        return self.amount_minor if self.direction == "inflow" else -self.amount_minor

    @property
    def title(self) -> str:
        """The label, with "(3/10)" for an instalment."""
        return self.label if self.count == 1 else f"{self.label} ({self.number}/{self.count})"


@dataclass(frozen=True)
class Pay:
    """What the projection needs of a payslip."""

    month: Month
    pay_date: date | None
    net_pay_minor: int
    tax_minor: int = 0  # income tax withheld


@dataclass(frozen=True)
class Flow:
    day: date
    label: str
    amount_minor: int  # signed: + in, - out
    kind: str  # salary, bonus, spending, tax, saving, card, planned, top-up, invest
    estimated: bool = False


@dataclass(frozen=True)
class Bonus:
    month_number: int  # 1-12
    extra_minor: int
    usual_minor: int
    before_tax: bool = False  # the income tax is paid apart, not withheld any more


@dataclass(frozen=True)
class Projection:
    start: date
    start_minor: int
    end: date
    flows: tuple[Flow, ...]
    daily: tuple[tuple[date, int], ...]  # balance at the end of each day, from the start
    reserve_minor: int
    card_average_minor: int  # a month's card spending in the months to come
    bonus: Bonus | None
    loan: "LoanAccountProjection | None" = None
    ceiling_minor: int = 0

    @property
    def transfers(self) -> list[Flow]:
        """The planned transfers to investments."""
        return [f for f in self.flows if f.kind == "invest"]

    @property
    def lowest(self) -> tuple[date, int]:
        return min(self.daily, key=lambda d: (d[1], d[0]))

    @property
    def free_to_move_minor(self) -> int:
        """Positive: can be moved out on the start day; negative: the top-up needed."""
        return self.lowest[1] - self.reserve_minor

    @property
    def first_below_reserve(self) -> tuple[date, int] | None:
        """The first day below the reserve, and by how much."""
        for day, balance in self.daily:
            if balance < self.reserve_minor:
                return day, self.reserve_minor - balance
        return None

    @property
    def first_below_zero(self) -> date | None:
        return next((day for day, balance in self.daily if balance < 0), None)

    def upcoming(self, limit: int = 20) -> list[tuple[Flow, int]]:
        """The next outflows with the balance at the end of their day."""
        by_day = dict(self.daily)
        outs = [f for f in self.flows if f.amount_minor < 0]
        return [(f, by_day[f.day]) for f in outs[:limit]]


def add_months(day: date, months: int) -> date:
    """The same day ``months`` later; past that month's end, its last day."""
    return (Month.of(day) + months).day(day.day)


def paid_on(day: date) -> date:
    """The day a salary reaches the account: a pay date on a Saturday or Sunday is paid the
    Friday before (the payslip keeps the nominal date, e.g. the 20th)."""
    return day - timedelta(days=max(0, day.weekday() - 4))


def find_bonus(pays: Sequence[Pay]) -> Bonus | None:
    """Of the last 12 payslips, the month furthest above the median net pay, if at least
    ``BONUS_THRESHOLD`` above it. When the latest one has no income tax withheld (ordinary
    taxation: the tax is a cost of its own), the older ones count before their tax:
    otherwise the bonus would be taxed twice."""
    recent = sorted(pays, key=lambda p: p.month)[-12:]
    if len(recent) < 3:
        return None
    before_tax = recent[-1].tax_minor == 0 and any(p.tax_minor for p in recent)
    paid = {p.month: p.net_pay_minor + (p.tax_minor if before_tax else 0) for p in recent}
    usual = round(statistics.median(paid.values()))
    top = max(paid, key=lambda m: paid[m])
    extra = paid[top] - usual
    if usual <= 0 or extra < BONUS_THRESHOLD * usual:
        return None
    return Bonus(top.number, extra, usual, before_tax)


def card_average(card_by_month: Mapping[Month, int], running_month: Month) -> int:
    """Average card spending of the ``CARD_AVERAGE_MONTHS`` complete months before the
    running month (a month without transactions counts as 0)."""
    months = [running_month - k for k in range(1, CARD_AVERAGE_MONTHS + 1)]
    return round(sum(card_by_month.get(m, 0) for m in months) / CARD_AVERAGE_MONTHS)


def project(
    start: date,
    start_minor: int,
    today: date,
    pays: Sequence[Pay],
    fixed_costs: Iterable[FixedCost],
    card_by_month: Mapping[Month, int],
    planned: Iterable[PlannedFlow],
    months: int = HORIZON_MONTHS,
    loan: "LoanAccountProjection | None" = None,
    card_one_off: Mapping[Month, int] | None = None,
    card_ahead: tuple[Month, int] | None = None,
) -> Projection:
    """``card_one_off``: the part of the card's spending that is for a project, left out of
    the average of the months to come. ``card_ahead``: the monthly spending to count on from
    a month (the year's budget), instead of that average."""
    end = add_months(start, months)
    running = Month.of(today)
    flows: list[Flow] = []

    def keep(day: date) -> bool:
        return start < day <= end

    month_list = list((Month.of(start) - 1).until(Month.of(end)))

    # Salary and bonus.
    bonus = find_bonus(pays)
    latest = max(pays, key=lambda p: p.month) if pays else None
    if latest is not None:
        pay_day = latest.pay_date.day if latest.pay_date else 20
        regular = latest.net_pay_minor
        if bonus is not None and latest.month.number == bonus.month_number:
            regular = bonus.usual_minor  # the latest payslip is the bonus month itself
        actual = {p.month: p for p in pays}
        for month in month_list:
            slip = actual.get(month)
            if slip is not None:  # a payslip already imported: its own net pay and date
                day = paid_on(slip.pay_date or month.day(pay_day))
                if keep(day):
                    flows.append(Flow(day, "Salary (payslip)", slip.net_pay_minor, "salary"))
                continue
            day = paid_on(month.day(pay_day))
            if not keep(day):
                continue
            flows.append(Flow(day, "Salary (net pay)", regular, "salary", estimated=True))
            if bonus is not None and month.number == bonus.month_number:
                label = f"Bonus (as last year, {'before tax' if bonus.before_tax else 'net'})"
                flows.append(Flow(day, label, bonus.extra_minor, "bonus", True))

    # Fixed costs.
    for cost in fixed_costs:
        for month in month_list:
            if not cost.due(month):
                continue
            day = month.day(cost.day_of_month)
            if keep(day):
                kind = {TAX: "tax", SAVING: "saving"}.get(cost.kind, "spending")
                flows.append(Flow(day, cost.name, -cost.amount_minor, kind))

    # Card bills.
    one_off = card_one_off or {}
    usual = {m: v - one_off.get(m, 0) for m, v in card_by_month.items()}
    average = card_average(usual, running)
    for month in month_list:
        day = (month + 1).day(CARD_DEBIT_DAY)
        if not keep(day):
            continue
        actual = card_by_month.get(month)
        usual_month = card_ahead[1] if card_ahead and month >= card_ahead[0] else average
        if month < running and actual is not None:
            amount, estimated = actual, False
        elif month == running:
            amount, estimated = max(actual or 0, usual_month), (actual or 0) < usual_month
        else:
            amount, estimated = usual_month, True
        if amount:
            flows.append(Flow(day, f"Card bill ({month})", -amount, "card", estimated))

    for p in planned:
        if keep(p.flow_date):
            flows.append(Flow(p.flow_date, p.title, p.signed_minor, "planned", p.estimated))

    if loan is not None:
        for day, amount in loan.top_ups:
            if keep(day):
                flows.append(Flow(day, f"Top-up to {loan.name}", -amount, "top-up", True))

    covered = sum(-f.amount_minor for f in flows if f.kind in ("spending", "tax", "card", "top-up"))
    reserve = round(covered / months)
    ceiling = round(reserve * CEILING_FACTOR)
    balances = _balances(start, start_minor, end, flows)
    paydays = sorted({f.day for f in flows if f.kind == "salary"})
    index = {day: i for i, (day, _) in enumerate(balances)}
    for n, payday in enumerate(paydays):
        i = index[payday]
        j = index[paydays[n + 1]] if n + 1 < len(paydays) else len(balances)
        cycle_low = min(b for _, b in balances[i:j])
        horizon_low = min(b for _, b in balances[i:])
        excess = min(cycle_low - ceiling, horizon_low - reserve)
        if excess < SWEEP_MINIMUM:
            continue
        amount = excess // SWEEP_ROUNDING * SWEEP_ROUNDING
        flows.append(Flow(payday, "To investments (above the ceiling)", -amount, "invest", True))
        balances[i:] = [(d, b - amount) for d, b in balances[i:]]
    flows.sort(key=lambda f: (f.day, -f.amount_minor))
    return Projection(
        start,
        start_minor,
        end,
        tuple(flows),
        tuple(balances),
        reserve,
        card_ahead[1] if card_ahead else average,
        bonus,
        loan,
        ceiling,
    )


def _balances(
    start: date, start_minor: int, end: date, flows: list[Flow]
) -> list[tuple[date, int]]:
    """The balance at the end of each day from ``start`` to ``end``."""
    by_day: dict[date, int] = {}
    for f in flows:
        by_day[f.day] = by_day.get(f.day, 0) + f.amount_minor
    daily = [(start, start_minor)]
    balance, day = start_minor, start
    while day < end:
        day += timedelta(days=1)
        balance += by_day.get(day, 0)
        daily.append((day, balance))
    return daily


TOP_UP_ROUNDING = 100_00


@dataclass(frozen=True)
class LoanAccountProjection:
    """The account paying the loan: its flows, the top-ups it needs, its balance."""

    name: str
    start: date
    start_minor: int
    floor_minor: int  # one instalment
    flows: tuple[Flow, ...]  # instalments (-) and distributions (+)
    top_ups: tuple[tuple[date, int], ...]
    lowest_minor: int  # with the top-ups


def project_loan_account(
    name: str,
    start: date,
    start_minor: int,
    end: date,
    instalments: Sequence[tuple[date, int]],
    distributions: Sequence[tuple[date, int]],
) -> LoanAccountProjection:
    """Day by day from ``start`` to ``end``: instalments out, distributions in. When the
    balance would fall below one instalment (the floor), a top-up that day brings it to the
    floor plus the instalments due before the next distribution, rounded up to CHF 100."""
    inside = [(d, a) for d, a in instalments if start < d <= end]
    ins = [(d, a) for d, a in distributions if start < d <= end]
    floor = max((a for _, a in inside), default=0)
    flows = [Flow(d, "SCPI loan instalment", -a, "loan") for d, a in inside]
    flows += [Flow(d, "SCPI distribution", a, "scpi", True) for d, a in ins]
    flows.sort(key=lambda f: (f.day, -f.amount_minor))
    by_day: dict[date, int] = {}
    for f in flows:
        by_day[f.day] = by_day.get(f.day, 0) + f.amount_minor
    next_in = sorted(d for d, _ in ins)
    top_ups: list[tuple[date, int]] = []
    balance, lowest, day = start_minor, start_minor, start
    while day < end:
        day += timedelta(days=1)
        balance += by_day.get(day, 0)
        if balance < floor:
            following = next((d for d in next_in if d > day), end)
            needed = sum(a for d, a in inside if day < d < following)
            target = floor + needed
            amount = -(-(target - balance) // TOP_UP_ROUNDING) * TOP_UP_ROUNDING
            top_ups.append((day, amount))
            balance += amount
        lowest = min(lowest, balance)
    return LoanAccountProjection(
        name, start, start_minor, floor, tuple(flows), tuple(top_ups), lowest
    )
