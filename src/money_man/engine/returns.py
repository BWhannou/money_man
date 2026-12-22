"""The Finance screen's returns (docs/finance.md, "Returns and costs"): what each account
earned over a year, whatever the money added or taken out meanwhile.

Money-weighted return: the rate r of the whole period such that

    start x (1 + r) + sum(flow x (1 + r)^share of the period left) = end

with a flow positive when put in and negative when taken out (or paid out, like a dividend
or a rent). It is the return of the period itself, not a yearly rate.

The pension fund (pillar 2) credits its interest once, on 31 December: it shows between the
December and January balance sheets, as the rise beyond a usual month's (``pension_interest``).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from statistics import median

LOWEST, HIGHEST = -0.9999, 10.0
MIN_RISES = 6  # monthly rises needed to know a usual month


def money_weighted_return(
    start: date, end: date, first_minor: int, last_minor: int, flows: Sequence[tuple[date, int]]
) -> float | None:
    """The period's return; None when nothing was invested or no single rate fits."""
    days = (end - start).days
    inside = [(day, amount) for day, amount in flows if start < day <= end and amount]
    if days <= 0 or (first_minor <= 0 and not any(amount > 0 for _, amount in inside)):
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


def index_return(
    index: Mapping[str, float], fx: Mapping[str, float], start: date, end: date
) -> float | None:
    """A foreign index in CHF between two months ("YYYY-MM" series)."""
    first, last = f"{start:%Y-%m}", f"{end:%Y-%m}"
    try:
        return index[last] * fx[last] / (index[first] * fx[first]) - 1
    except KeyError:
        return None
