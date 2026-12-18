"""Year-on-year change of net worth, and how much of it was new money.

Each balance sheet is compared with the one closest to a year before it (350 to 380 days
earlier). The change splits into:

- new money: what the cash flow statement says was kept over the months in between, that is
  saving + investment = after-tax income (with the employer's money) - spending;
- market and other: the rest. Fund prices, the house value, pension updates, the exchange
  rate of the loan, and spending the app does not see.

The split needs every month of the window in the statement (a payslip each month); without
one, only the total is known. Both parts are relative to the net worth at the start.

Once a year, the banks' transaction lists check it (``AccountCheck``): for each account whose
flows are imported over the whole window, market = change in value - money put in + money
taken out (dividends left in the account are market). Cash, savings and card accounts have
no market part. The other accounts (pension, real estate, ...) stay unchecked until their
flows are imported too.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from ..models.month import Month
from .balance_sheet import NetWorthPoint

MIN_DAYS, MAX_DAYS, YEAR_DAYS = 350, 380, 365  # a year, give or take two weeks
AVERAGE_OVER = 12  # the reference: the average of the last 12 year-on-year changes


NO_MARKET_TYPES = frozenset({"cash", "savings", "credit_card"})  # their change is new money


@dataclass(frozen=True)
class AccountCheck:
    """One account's year, from its imported flows."""

    account_id: str
    name: str
    start_minor: int
    end_minor: int
    money_in_minor: int  # put in less taken out over the window

    @property
    def market_minor(self) -> int:
        return self.end_minor - self.start_minor - self.money_in_minor


@dataclass(frozen=True)
class YearCheck:
    """The window's accounts with a market part: checked by their flows, or not."""

    accounts: tuple[AccountCheck, ...] = ()
    unchecked: tuple[str, ...] = ()  # names of the accounts without flows for the window

    @property
    def market_minor(self) -> int:
        return sum(a.market_minor for a in self.accounts)

    @property
    def complete(self) -> bool:
        return bool(self.accounts) and not self.unchecked


@dataclass(frozen=True)
class YearChange:
    start: date
    end: date
    start_minor: int
    end_minor: int
    new_money_minor: int | None = None  # None: a month of the window has no statement
    check: YearCheck = YearCheck()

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

    @property
    def checked_market(self) -> float | None:
        """The market part from the imported flows, once every account is checked."""
        if not self.check.complete or self.start_minor <= 0:
            return None
        return self.check.market_minor / self.start_minor


def window_months(start: date, end: date) -> list[str]:
    """The statement months a window covers: the month after the start's to the end's."""
    return [str(m) for m in (Month.of(start) + 1).until(Month.of(end))]


@dataclass(frozen=True)
class AccountYear:
    """What ``check_year`` needs of an account."""

    account_id: str
    name: str
    account_type: str
    values: Mapping[date, int]  # balance per snapshot date (liabilities negative)
    flows: Sequence[tuple[date, int]]  # (booked, + put in / - taken out)
    periods: Sequence[tuple[date, date]]  # imported periods of flows


def check_year(accounts: Iterable[AccountYear], start: date, end: date) -> YearCheck:
    """The window's market part, account by account, from the imported flows."""
    checked: list[AccountCheck] = []
    unchecked: list[str] = []
    for a in accounts:
        first, last = a.values.get(start, 0), a.values.get(end, 0)
        if a.account_type in NO_MARKET_TYPES or (first == 0 and last == 0):
            continue
        if not any(p_start <= start and end <= p_end for p_start, p_end in a.periods):
            unchecked.append(a.name)
            continue
        money_in = sum(amount for day, amount in a.flows if start < day <= end)
        checked.append(AccountCheck(a.account_id, a.name, first, last, money_in))
    return YearCheck(tuple(checked), tuple(unchecked))


def year_on_year(
    history: Sequence[NetWorthPoint],
    new_money: Callable[[list[str]], int | None] = lambda months: None,
    check: Callable[[date, date], YearCheck] = lambda start, end: YearCheck(),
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
                check(start.snapshot_date, point.snapshot_date),
            )
        )
    return changes


def average(changes: Sequence[YearChange]) -> float | None:
    """The mean of the last 12 year-on-year changes; None with fewer than 12."""
    values = [c.relative for c in changes[-AVERAGE_OVER:] if c.relative is not None]
    return sum(values) / len(values) if len(values) == AVERAGE_OVER else None
