"""The plan of a yearly goal: its target spread over the months (docs/goals.md, "Milestones").

Every yearly goal is followed as a **change since 1 January** (for a level goal such as net
worth: the value less its value on the balance sheet on or before 1 January). A plan is made
from a balance sheet on date S (in December before the year, or during it); it stores:

- ``start_change``: the change already made on S (0 for a plan made before the year);
- the forecast's **shape** after S: for each month-end m of the year after S's month,
  ``share(m) = F(m) / F(December)``, where F is the forecast's change of the metric since S;
- for net-worth goals, the forecast's saving since S (``saved_path``), to split the plan into
  saved and market.

Then, whatever the target (it may be edited later):

    expected(m) = start_change + (target_change - start_change) x share(m)

A shape that does not lead to the target (F(December) of the wrong sign or 0), or that goes
backwards by more than ``BACKWARDS_LIMIT`` of the way, is replaced by a straight line; so is
one that covers less than ``SHAPE_MINIMUM`` of the target: a single small transfer in
February must not ask for the whole target in February.
Months up to S's month expect ``start_change``. Between two month-ends, the expected value is
interpolated by day.
"""

import calendar
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from ..models.month import Month

BACKWARDS_LIMIT = 0.10
SHAPE_MINIMUM = 0.5  # of the target: the forecast's change that gives a usable shape
DEFAULT_TOLERANCE = 0.02  # of the year's target change: within it, on track
AHEAD, ON_TRACK, BEHIND, REACHED = "ahead", "on track", "behind", "reached"
ON_COURSE, SHORT = "on course", "short"  # from the forecast, before there is a year to judge


def year_months(year: int) -> list[Month]:
    return list(Month(year, 1).until(Month(year, 12)))


def shares(path: Sequence[int], direction: int, wanted: int = 0) -> tuple[tuple[float, ...], bool]:
    """The share of the way reached at each month-end, from the forecast's change since the
    plan's start (``path``), and whether the straight line replaced it. ``direction``: +1
    when the goal asks for a rise, -1 for a fall (a debt, a spending cap). ``wanted``: the
    change the goal asks for over ``path``."""
    n = len(path)
    if n == 0:
        return (), True
    line = tuple((k + 1) / n for k in range(n))
    last = path[-1]
    if last == 0 or (last > 0) != (direction > 0) or abs(last) < SHAPE_MINIMUM * abs(wanted):
        return line, True
    found = tuple(value / last for value in path)
    best = 0.0
    for share in found:
        if best - share > BACKWARDS_LIMIT:
            return line, True
        best = max(best, share)
    return found, False


@dataclass(frozen=True)
class Plan:
    goal_id: str
    year: int
    made_on: date
    from_date: date  # the balance sheet the plan starts from
    start_change_minor: int
    months: tuple[Month, ...]  # the year's month-ends after from_date's month
    shares: tuple[float, ...]
    saved_path: tuple[int, ...] | None  # forecast saving since from_date, per month
    linear: bool
    reason: str | None = None  # why it was re-planned
    replans: int = 0  # how many plans of this goal came before

    def expected_month_end(self, target_change: int, month: Month) -> int:
        """The expected change since 1 January at the end of ``month``."""
        if month < Month(self.year, 1):
            return 0
        if month not in self.months:
            if self.months and month > self.months[-1]:
                month = self.months[-1]
            else:
                return self.start_change_minor
        share = self.shares[self.months.index(month)]
        return self.start_change_minor + round((target_change - self.start_change_minor) * share)

    def expected_on(self, target_change: int, day: date) -> int:
        """The expected change on ``day``, between the month-ends by day."""
        if day <= self.from_date:
            return self.start_change_minor if day.year == self.year else 0
        before = self.expected_month_end(target_change, Month.of(day) - 1)
        after = self.expected_month_end(target_change, Month.of(day))
        days = calendar.monthrange(day.year, day.month)[1]
        return before + round((after - before) * day.day / days)

    def expected_saved(self, month: Month) -> int | None:
        """The forecast's saving from the plan's start to the end of ``month``."""
        if self.saved_path is None:
            return None
        if month not in self.months:
            return 0 if not self.months or month < self.months[0] else self.saved_path[-1]
        return self.saved_path[self.months.index(month)]


def make_plan(
    goal_id: str,
    year: int,
    made_on: date,
    from_date: date,
    start_change_minor: int,
    path: Sequence[tuple[str, int]],  # forecast months (YYYY-MM) and change since from_date
    direction: int,
    saved_path: Sequence[int] | None = None,
    reason: str | None = None,
    target_change: int | None = None,
) -> Plan:
    """A plan from the forecast's path; only the months of ``year`` after from_date's month
    are kept."""
    first = Month.of(from_date)
    kept = [
        (i, month, v)
        for i, (m, v) in enumerate(path)
        if (month := Month.parse(m)).year == year and month > first
    ]
    months = tuple(m for _, m, _ in kept)
    found, linear = shares(
        [v for _, _, v in kept],
        direction,
        0 if target_change is None else target_change - start_change_minor,
    )
    saved = tuple(saved_path[i] for i, _, _ in kept) if saved_path is not None else None
    return Plan(
        goal_id,
        year,
        made_on,
        from_date,
        start_change_minor,
        months,
        found,
        saved,
        linear,
        reason,
    )


def straight_plan(
    goal_id: str, year: int, made_on: date, from_date: date, start_change_minor: int
) -> Plan:
    """A plan without a forecast shape: a straight line to December (money given)."""
    first = Month.of(from_date)
    months = tuple(m for m in year_months(year) if m > first)
    return Plan(
        goal_id,
        year,
        made_on,
        from_date,
        start_change_minor,
        months,
        tuple((k + 1) / len(months) for k in range(len(months))),
        None,
        True,
    )


def status(
    actual_change: int,
    expected_change: int,
    target_change: int,
    direction: int,
    tolerance: float = DEFAULT_TOLERANCE,
) -> tuple[str, int]:
    """(status, gap): the gap is positive when ahead, in CHF centimes."""
    gap = (actual_change - expected_change) * direction
    band = abs(target_change) * tolerance
    if gap > band:
        return AHEAD, gap
    if gap < -band:
        return BEHIND, gap
    return ON_TRACK, gap
