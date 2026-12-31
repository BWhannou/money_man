"""Financial Freedom ("Coast FI", ROADMAP Phase 5d slice 2, docs/finance.md).

The day the money already in the counted accounts, left to grow with nothing more added
(except the mandatory pension contributions, which go on with the salary), will reach what
retirement needs. Every amount is nominal: the spending and the pension are raised by
inflation up to retirement, and the returns include inflation, so both sides are in the same
francs.

- Need at retirement = (spending - pension), both raised by inflation, / withdrawal rate.
- Needed on a date: the amount that, spread over the accounts as they are then and each
  growing at its own return, reaches the need at retirement once the mandatory contributions
  still to come are counted:  needed x sum(share_i x (1 + r_i)^years left)
  = need - value at retirement of the mandatory contributions from that date.
- At today's pace: each account grows at its return and receives what went into it over the
  last 12 months, raised each year by the salary growth.

Pure: amounts in centimes in and out, floats only inside the compounding.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date

DAYS_PER_YEAR = 365.25


def years_between(start: date, end: date) -> float:
    return (end - start).days / DAYS_PER_YEAR


@dataclass(frozen=True)
class Holding:
    """A counted account: its value, its yearly return, what went in over the last 12
    months, and of that the mandatory part (pension contributions from the payslip)."""

    id: str
    name: str
    value_minor: int
    rate: float
    money_in_minor: int = 0
    mandatory_minor: int = 0


@dataclass(frozen=True)
class FreedomInputs:
    today: date
    target: date  # the end of the target year
    retirement: date
    spending_minor: int  # a year's spending, today's francs
    pension_minor: int  # a year's state pension (AVS) at retirement, today's francs
    withdrawal_rate: float
    inflation: float
    salary_growth: float
    holdings: Sequence[Holding]
    count_mandatory: bool = True  # the mandatory contributions go on after Freedom
    # Per year, the money into each account, when it is known better than today's pace.
    money_in: Mapping[int, Sequence[float]] = field(default_factory=dict)


@dataclass(frozen=True)
class PathPoint:
    day: date
    projected_minor: int  # the counted accounts at today's pace
    needed_minor: int  # what they must hold that day to coast


@dataclass(frozen=True)
class FreedomResult:
    name: str
    inputs: FreedomInputs
    spending_at_retirement_minor: int
    pension_at_retirement_minor: int
    need_minor: int  # capital needed at retirement (francs of then)
    need_today_minor: int  # the same in today's francs
    mandatory_at_retirement_minor: int  # from the target date (0 when not counted)
    path: tuple[PathPoint, ...]  # today, then each year end to retirement
    reached: date | None  # the first point at or above the need; None: not before retirement

    def at(self, day: date) -> PathPoint:
        return next(p for p in self.path if p.day >= day)

    @property
    def today(self) -> PathPoint:
        return self.path[0]

    @property
    def target(self) -> PathPoint:
        return self.at(self.inputs.target)

    @property
    def gap_minor(self) -> int:
        """At the target date: positive ahead, negative behind."""
        return self.target.projected_minor - self.target.needed_minor

    @property
    def mix_return(self) -> float:
        """The counted accounts' return weighted by their value at the target date (shown;
        the calculation itself uses each account's own return)."""
        return _mix_return(self.inputs.holdings, _values_at(self, self.inputs.target))

    @property
    def extra_per_year_minor(self) -> int:
        """When behind: the same amount added each year until the target closes the gap,
        spread like the accounts at the target and growing at their returns."""
        if self.gap_minor >= 0:
            return 0
        days = [p.day for p in self.path if p.day <= self.inputs.target]
        weights = _values_at(self, self.inputs.target)
        total = sum(weights) or 1.0
        factor = 0.0
        for start, end in zip(days, days[1:], strict=False):
            length = years_between(start, end)
            left = years_between(end, self.inputs.target)
            factor += length * sum(
                w / total * (1 + h.rate) ** left
                for w, h in zip(weights, self.inputs.holdings, strict=True)
            )
        return round(-self.gap_minor / factor) if factor else 0


def _mix_return(holdings: Sequence[Holding], values: Sequence[float]) -> float:
    total = sum(values)
    if total <= 0:
        return 0.0
    return sum(v * h.rate for v, h in zip(values, holdings, strict=True)) / total


def _values_at(result: FreedomResult, day: date) -> list[float]:
    return list(_project(result.inputs)[_index(result, day)][1])


def _index(result: FreedomResult, day: date) -> int:
    return next(i for i, p in enumerate(result.path) if p.day >= day)


def _days(inputs: FreedomInputs) -> list[date]:
    days = [inputs.today]
    year = inputs.today.year
    while date(year, 12, 31) < inputs.retirement:
        if date(year, 12, 31) > inputs.today:
            days.append(date(year, 12, 31))
        year += 1
    days.append(inputs.retirement)
    return days


def paces(holdings: Sequence[Holding]) -> list[float]:
    """The yearly money in per account. A net outflow (a sale) is taken from the other
    accounts' voluntary money in, pro rata, so the total stays what really went in and no
    account is projected below zero."""
    pace = [float(h.money_in_minor) for h in holdings]
    out = -sum(p for p in pace if p < 0)
    if out:
        pace = [max(p, 0.0) for p in pace]
        voluntary = [max(p - h.mandatory_minor, 0.0) for p, h in zip(pace, holdings, strict=True)]
        room = sum(voluntary)
        taken = min(out, room)
        pace = [
            p - (v / room * taken if room else 0.0) for p, v in zip(pace, voluntary, strict=True)
        ]
    return pace


def share_out(
    holdings: Sequence[Holding], total: float, orders: Sequence[int], raised: float = 1.0
) -> list[float]:
    """A year's money in over the accounts: the mandatory contributions (raised with the
    salary), then the standing orders, then the rest as today's pace splits it. Too little
    money lowers the orders; the mandatory contributions stay."""
    found = [h.mandatory_minor * raised for h in holdings]
    left = max(total - sum(found), 0.0)
    asked = float(sum(orders))
    if asked:
        part = min(1.0, left / asked)
        found = [f + o * part for f, o in zip(found, orders, strict=True)]
        left -= asked * part
    weights = [
        max(p - h.mandatory_minor - o, 0.0)
        for p, h, o in zip(paces(holdings), holdings, orders, strict=True)
    ]
    if not sum(weights):  # nothing went in freely last year: like the balances
        weights = [0.0 if h.mandatory_minor else float(max(h.value_minor, 0)) for h in holdings]
    whole = sum(weights)
    return [f + (left * w / whole if whole else 0.0) for f, w in zip(found, weights, strict=True)]


def _project(inputs: FreedomInputs) -> list[tuple[date, list[float]]]:
    """The counted accounts on each day at today's pace."""
    pace = paces(inputs.holdings)
    values = [float(h.value_minor) for h in inputs.holdings]
    days = _days(inputs)
    found = [(days[0], values)]
    for start, end in zip(days, days[1:], strict=False):
        length = years_between(start, end)
        raise_ = (1 + inputs.salary_growth) ** years_between(inputs.today, start)
        known = inputs.money_in.get(end.year)
        added = [p * raise_ for p in pace] if known is None else known
        values = [
            v * (1 + h.rate) ** length + a * length
            for v, h, a in zip(values, inputs.holdings, added, strict=True)
        ]
        found.append((end, values))
    return found


def mandatory_value(inputs: FreedomInputs, start: date) -> float:
    """At retirement, the value of the mandatory contributions paid from ``start``: each
    account's yearly mandatory amount, raised by the salary growth, growing at its rate."""
    if not inputs.count_mandatory:
        return 0.0
    left = years_between(start, inputs.retirement)
    if left <= 0:
        return 0.0
    g = inputs.salary_growth
    total = 0.0
    for h in inputs.holdings:
        if h.mandatory_minor <= 0:
            continue
        paid = h.mandatory_minor * (1 + g) ** years_between(inputs.today, start)
        r = h.rate
        if abs(r - g) < 1e-9:
            total += paid * left * (1 + r) ** (left - 1)
        else:
            total += paid * ((1 + r) ** left - (1 + g) ** left) / (r - g)
    return total


def freedom(inputs: FreedomInputs, name: str = "Baseline") -> FreedomResult:
    to_retirement = years_between(inputs.today, inputs.retirement)
    rise = (1 + inputs.inflation) ** to_retirement
    spending = inputs.spending_minor * rise
    pension = inputs.pension_minor * rise
    need = max(spending - pension, 0.0) / inputs.withdrawal_rate
    path: list[PathPoint] = []
    for day, values in _project(inputs):
        left = years_between(day, inputs.retirement)
        total = sum(values)
        if total > 0:
            shares = [v / total for v in values]
        else:  # nothing yet: spread like the values today, else evenly
            today = [float(max(h.value_minor, 0)) for h in inputs.holdings]
            base = sum(today) or float(len(today) or 1)
            shares = [(t / base) if sum(today) else 1 / base for t in today]
        growth = sum(s * (1 + h.rate) ** left for s, h in zip(shares, inputs.holdings, strict=True))
        still = max(need - mandatory_value(inputs, day), 0.0)
        needed = still / growth if growth else still
        path.append(PathPoint(day, round(total), round(needed)))
    reached = next((p.day for p in path if p.projected_minor >= p.needed_minor), None)
    return FreedomResult(
        name,
        inputs,
        round(spending),
        round(pension),
        round(need),
        round(need / rise),
        round(mandatory_value(inputs, inputs.target)),
        tuple(path),
        reached,
    )
