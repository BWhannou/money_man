"""The Finance screen's returns (docs/finance.md, "Returns and costs"): what each account
earned over a year, whatever the money added or taken out meanwhile.

Money-weighted return: the rate r of the whole period such that

    start x (1 + r) + sum(flow x (1 + r)^share of the period left) = end

with a flow positive when put in and negative when taken out (or paid out, like a dividend
or a rent). It is the return of the period itself, not a yearly rate.

The pension fund (pillar 2) credits its interest once, on 31 December: it shows between the
December and January balance sheets, as the rise beyond a usual month's (``pension_interest``).
"""

from bisect import bisect_right
from calendar import monthrange
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from statistics import median

LOWEST, HIGHEST = -0.9999, 10.0
STALE_DAYS = 31  # the last index value stands in for this long
MIN_RISES = 6  # monthly rises needed to know a usual month


def money_weighted_return(
    start: date, end: date, first_minor: int, last_minor: int, flows: Sequence[tuple[date, int]]
) -> float | None:
    """The period's return; None when nothing was invested before the last day (money put in
    that day has earned nothing yet) or no single rate fits."""
    days = (end - start).days
    inside = [(day, amount) for day, amount in flows if start < day <= end and amount]
    if days <= 0 or (
        first_minor <= 0 and not any(amount > 0 and day < end for day, amount in inside)
    ):
        return None
    if last_minor == 0 and not any(amount < 0 for _, amount in inside):
        return -1.0  # everything is lost

    def gap(rate: float) -> float:
        grown = first_minor * (1 + rate)
        grown += sum(a * (1 + rate) ** ((end - day).days / days) for day, a in inside)
        return grown - last_minor

    low, high = LOWEST, HIGHEST
    if gap(low) * gap(high) > 0:
        return None
    for _ in range(80):
        middle = (low + high) / 2
        if gap(low) * gap(middle) <= 0:
            high = middle
        else:
            low = middle
    return (low + high) / 2


@dataclass(frozen=True)
class PensionInterest:
    interest_minor: int
    base_minor: int  # the balance at the start of the year, which the interest is counted on

    @property
    def rate(self) -> float:
        return self.interest_minor / self.base_minor


def pension_base(values: Mapping[date, int], year: int) -> int | None:
    """The balance at the start of the year: its January balance sheet, which already has the
    interest of the year before."""
    days = [d for d in values if (d.year, d.month) == (year, 1)]
    return values[max(days)] if days and values[max(days)] > 0 else None


def pension_interest(values: Mapping[date, int], year: int) -> PensionInterest | None:
    """The year's interest, estimated: the rise from the December to the next January (or
    February) balance sheet less the usual monthly rise, the median of the year's (so the
    bonus month does not count). None while it does not show yet."""
    monthly: dict[int, int] = {}  # the last balance of each month, by month number
    for day in sorted(values):
        monthly[day.year * 12 + day.month] = values[day]
    january = year * 12 + 1
    base = pension_base(values, year)
    rises = [
        monthly[m + 1] - monthly[m]
        for m in range(january, january + 11)
        if m in monthly and m + 1 in monthly
    ]
    december = monthly.get(january + 11)
    if base is None or december is None or len(rises) < MIN_RISES:
        return None
    usual = median(rises)
    for months in (1, 2):  # February: the January sheet still had the old certificate
        later = monthly.get(january + 11 + months)
        if later is not None:
            extra = round(later - december - months * usual)
            if extra > usual / 2:
                return PensionInterest(extra, base)
    return None


@dataclass(frozen=True)
class DailyIndex:
    """A foreign index in CHF, known at month ends and estimated on the days between: the
    same growth every day from one to the next."""

    points: tuple[tuple[date, float], ...]

    @classmethod
    def of(cls, index: Mapping[str, float], fx: Mapping[str, float], as_of: date) -> "DailyIndex":
        """From "YYYY-MM" series; the month in progress holds the value of ``as_of``, the day
        they were fetched."""
        points = []
        for month in sorted(set(index) & set(fx)):
            year, number = map(int, month.split("-"))
            last = date(year, number, monthrange(year, number)[1])
            points.append((min(last, as_of), index[month] * fx[month]))
        return cls(tuple(points))

    def level(self, day: date) -> float | None:
        """None before the first point, or too long after the last one."""
        if not self.points or day < self.points[0][0]:
            return None
        place = bisect_right(self.points, day, key=lambda p: p[0])
        before, low = self.points[place - 1]
        if place == len(self.points):
            return low if (day - before).days <= STALE_DAYS else None
        after, high = self.points[place]
        return low * (high / low) ** ((day - before).days / (after - before).days)

    def change(self, start: date, end: date) -> float | None:
        first, last = self.level(start), self.level(end)
        return last / first - 1 if first and last else None

    def same_money(
        self, start: date, end: date, first_minor: int, flows: Sequence[tuple[date, int]]
    ) -> float | None:
        """The money-weighted return of the same money put in the index and taken out of it on
        the same days: what an account's own return can be compared with."""
        worth = 0.0
        inside = [(day, amount) for day, amount in flows if start < day <= end]
        for day, amount in [(start, first_minor), *inside]:
            change = self.change(day, end)
            if change is None:
                return None
            worth += amount * (1 + change)
        return money_weighted_return(start, end, first_minor, round(worth), inside)
