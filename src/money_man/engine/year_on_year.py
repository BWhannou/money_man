"""Year-on-year change of net worth, and how much of it was new money.

Each balance sheet is compared with the one closest to a year before it (350 to 380 days
earlier). The change splits into:

- new money: what the cash flow statement says was kept over the months in between, that is
  saving + investment = after-tax income (with the employer's money) - spending;
- market and other: the rest. Fund prices, the house value, pension updates, the exchange
  rate of the loan, and spending the app does not see.

The split needs every month of the window in the statement (a payslip each month); without
one, only the total is known. Both parts are relative to the net worth at the start.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date

from .balance_sheet import NetWorthPoint

MIN_DAYS, MAX_DAYS, YEAR_DAYS = 350, 380, 365  # a year, give or take two weeks
AVERAGE_OVER = 12  # the reference: the average of the last 12 year-on-year changes


@dataclass(frozen=True)
class YearChange:
    start: date
    end: date
    start_minor: int
    end_minor: int
    new_money_minor: int | None = None  # None: a month of the window has no statement

    @property
    def change_minor(self) -> int:
        return self.end_minor - self.start_minor

    @property
    def relative(self) -> float | None:
        return self.change_minor / self.start_minor if self.start_minor > 0 else None

    @property
    def new_money(self) -> float | None:
        if self.new_money_minor is None or self.start_minor <= 0:
            return None
        return self.new_money_minor / self.start_minor

    @property
    def market_minor(self) -> int | None:
        if self.new_money_minor is None:
            return None
        return self.change_minor - self.new_money_minor

    @property
    def market(self) -> float | None:
        relative, new = self.relative, self.new_money
        return None if relative is None or new is None else relative - new


def window_months(start: date, end: date) -> list[str]:
    """The statement months a window covers: the month after the start's to the end's."""
    months = []
    year, month = start.year, start.month
    while True:
        month += 1
        if month > 12:
            year, month = year + 1, 1
        if (year, month) > (end.year, end.month):
            return months
        months.append(f"{year}-{month:02d}")


def year_on_year(
    history: Sequence[NetWorthPoint],
    new_money: Callable[[list[str]], int | None] = lambda months: None,
) -> list[YearChange]:
    """One change per balance sheet with one about a year before it, oldest first."""
    changes = []
    for i, point in enumerate(history):
        earlier = [
            p
            for p in history[:i]
            if MIN_DAYS <= (point.snapshot_date - p.snapshot_date).days <= MAX_DAYS
        ]
        if not earlier:
            continue
        start = min(
            earlier, key=lambda p: abs((point.snapshot_date - p.snapshot_date).days - YEAR_DAYS)
        )
        changes.append(
            YearChange(
                start.snapshot_date,
                point.snapshot_date,
                start.net_worth_minor,
                point.net_worth_minor,
                new_money(window_months(start.snapshot_date, point.snapshot_date)),
            )
        )
    return changes


def average(changes: Sequence[YearChange]) -> float | None:
    """The mean of the last 12 year-on-year changes; None with fewer than 12."""
    values = [c.relative for c in changes[-AVERAGE_OVER:] if c.relative is not None]
    return sum(values) / len(values) if len(values) == AVERAGE_OVER else None
