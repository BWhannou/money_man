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
CHECKED, ESTIMATE, NOT_SPLIT = "checked", "estimate", "not split"


@dataclass(frozen=True)
class Split:
    """How one year-on-year change splits, the one place the Overview's tile and chart read
    it from: checked (every account checked: the market from the accounts, a loss apart, new
    money the rest), else the estimate (new money from the statement, market the rest), else
    not split. Shares are relative to net worth at the start; the parts add up to the
    change."""

    source: str
    new_money: float = 0.0
    market: float = 0.0
    loss: float = 0.0
    new_money_minor: int = 0
    market_minor: int = 0
    loss_minor: int = 0


NO_MARKET_TYPES = frozenset({"cash", "savings", "credit_card"})  # their change is new money
# Checked only with a bank's transaction list; the other accounts with a market part (pension,
# 3a, the equity plan, real estate, loans) are checked with what the app records of them.
LIST_TYPES = frozenset({"investment", "brokerage"})
IMPORTED = "transaction list"
NOTHING_RECORDED = "nothing recorded"
LIST_GRACE_DAYS = 7  # a trade of a list's last days may not be booked by the bank yet
LIST_VALID_DAYS = 365  # lists are imported yearly: one checks windows up to a year after it
WITH_TRADES = "transaction list + trades"


@dataclass(frozen=True)
class AccountCheck:
    """One account's year, from its imported flows."""

    account_id: str
    name: str
    start_minor: int
    end_minor: int
    money_in_minor: int  # put in less taken out over the window
    source: str = IMPORTED  # where the money put in comes from
    loss: bool = False  # marked as a loss: money lost for good (a loan not repaid), not market
    flows: tuple[tuple[date, int], ...] = ()  # the money put in, by day (sums to it)

    @property
    def rest_minor(self) -> int:
        """What the money put in does not explain: market, or the loss."""
        return self.end_minor - self.start_minor - self.money_in_minor

    @property
    def market_minor(self) -> int:
        return 0 if self.loss else self.rest_minor

    @property
    def loss_minor(self) -> int:
        return self.rest_minor if self.loss else 0


@dataclass(frozen=True)
class YearCheck:
    """The window's accounts with a market part: checked by their flows (imported or
    recorded in the app), or not."""

    accounts: tuple[AccountCheck, ...] = ()
    unchecked: tuple[str, ...] = ()  # investment accounts without a list for the window

    @property
    def market_minor(self) -> int:
        return sum(a.market_minor for a in self.accounts)

    @property
    def loss_minor(self) -> int:
        return sum(a.loss_minor for a in self.accounts)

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

    @property
    def checked_loss(self) -> float | None:
        """The accounts marked as a loss, once every account is checked."""
        if not self.check.complete or self.start_minor <= 0:
            return None
        return self.check.loss_minor / self.start_minor


def split_of(change: "YearChange") -> Split:
    start, relative = change.start_minor, change.relative
    if relative is None or start <= 0:
        return Split(NOT_SPLIT)
    check = change.check
    if check.complete:
        market, loss = check.market_minor, check.loss_minor
        new = change.change_minor - market - loss
        return Split(CHECKED, new / start, market / start, loss / start, new, market, loss)
    if change.new_money_minor is not None:
        new = change.new_money_minor
        market = change.change_minor - new
        return Split(ESTIMATE, new / start, market / start, 0.0, new, market, 0)
    return Split(NOT_SPLIT)


def window_months(start: date, end: date) -> list[Month]:
    """The statement months a window covers: the month after the start's to the end's."""
    return list((Month.of(start) + 1).until(Month.of(end)))


@dataclass(frozen=True)
class AccountYear:
    """What ``check_year`` needs of an account."""

    account_id: str
    name: str
    account_type: str
    values: Mapping[date, int]  # balance per snapshot date (liabilities negative)
    flows: Sequence[tuple[date, int]]  # (booked, + put in / - taken out)
    periods: Sequence[tuple[date, date]]  # imported periods of flows
    # What the app records of the money put in: (day, amount, source), e.g. "payslips".
    recorded: Sequence[tuple[date, int, str]] = ()
    loss: bool = False  # marked as a loss on the Overview
    trades: Sequence[tuple[date, int]] = ()  # recorded in the app: (day, + bought / - sold)


def check_year(accounts: Iterable[AccountYear], start: date, end: date) -> YearCheck:
    """The window's market part, account by account: from the imported flows, else (but for
    investment accounts, which need their list) from what the app records."""
    checked: list[AccountCheck] = []
    unchecked: list[str] = []
    for a in accounts:
        first, last = a.values.get(start, 0), a.values.get(end, 0)
        if a.account_type in NO_MARKET_TYPES or (first == 0 and last == 0):
            continue
        # Lists are imported once a year: one keeps checking the windows that end up to a
        # year after it, the trades recorded in the app filling the time since (a list of
        # 18.12.2026 checks to 18.12.2027). A trade of the list's last days that the bank
        # has not booked yet (no flow of that amount near it) counts too.
        covering = [
            p_end
            for p_start, p_end in a.periods
            if p_start <= start and (end - p_end).days <= LIST_VALID_DAYS
        ]
        if covering:
            listed_to = min(max(covering), end)
            listed = [(day, amount) for day, amount in a.flows if start < day <= listed_to]
            gap = [(day, amount) for day, amount in a.trades if listed_to < day <= end]
            gap += [
                (day, amount)
                for day, amount in a.trades
                if (listed_to - day).days < LIST_GRACE_DAYS
                and start < day <= listed_to
                and not any(
                    amount == flow and abs((booked - day).days) <= LIST_GRACE_DAYS
                    for booked, flow in a.flows
                )
            ]
            source = WITH_TRADES if gap else IMPORTED
            flows = (*listed, *gap)
            money_in = sum(amount for _, amount in flows)
            checked.append(
                AccountCheck(a.account_id, a.name, first, last, money_in, source, a.loss, flows)
            )
            continue
        if a.account_type in LIST_TYPES:
            unchecked.append(a.name)
            continue
        recorded = [entry for entry in a.recorded if start < entry[0] <= end]
        sources = list(dict.fromkeys(source for _, _, source in recorded))
        checked.append(
            AccountCheck(
                a.account_id,
                a.name,
                first,
                last,
                sum(amount for _, amount, _ in recorded),
                " + ".join(sources) if sources else NOTHING_RECORDED,
                a.loss,
                tuple((day, amount) for day, amount, _ in recorded),
            )
        )
    return YearCheck(tuple(checked), tuple(unchecked))


def year_on_year(
    history: Sequence[NetWorthPoint],
    new_money: Callable[[list[Month]], int | None] = lambda months: None,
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
