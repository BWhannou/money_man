"""Positions valued at their latest price, allocation versus target, and reconciliation with
the balance sheet (ROADMAP.md Phase 4).

value       = quantity x latest CHF price (rounded to the centime once per position)
gain        = value - cost basis
allocation  = value of an asset class / value of the account's positions
target      = sum of the target weights of the class's positions (weights are shares of the
              account's portfolio; they need not add up to 1)
difference  = positions total - the account's latest balance-sheet balance
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Decimal

from ..models.money import from_minor, round_to_minor
from ..models.month import month_text

_RATE = Decimal("0.0001")


@dataclass(frozen=True)
class PositionRow:
    id: str
    account_id: str
    instrument_id: str
    name: str
    asset_class: str
    quantity: Decimal
    cost_basis_minor: int
    target_weight: Decimal | None
    price: Decimal | None
    price_date: date | None
    expense_ratio: Decimal | None = None
    quote_price: Decimal | None = None  # as quoted, in quote_currency (fetched prices)
    quote_currency: str | None = None

    @property
    def value_minor(self) -> int:
        if self.price is None:
            return 0
        return round_to_minor(self.quantity * self.price)[0]

    @property
    def gain_minor(self) -> int:
        return self.value_minor - self.cost_basis_minor


@dataclass(frozen=True)
class ClassAllocation:
    asset_class: str
    value_minor: int
    weight: Decimal | None
    target: Decimal | None

    @property
    def gap(self) -> Decimal | None:
        if self.weight is None or self.target is None:
            return None
        return self.weight - self.target


@dataclass(frozen=True)
class AccountPortfolio:
    account_id: str
    positions: tuple[PositionRow, ...]
    balance_minor: int | None  # latest balance-sheet balance
    balance_date: date | None

    @property
    def value_minor(self) -> int:
        return sum(p.value_minor for p in self.positions)

    @property
    def cost_minor(self) -> int:
        return sum(p.cost_basis_minor for p in self.positions)

    @property
    def difference_minor(self) -> int | None:
        return None if self.balance_minor is None else self.value_minor - self.balance_minor

    @property
    def reconciled(self) -> bool:
        """Within half a centime per position, since each value is rounded once."""
        difference = self.difference_minor
        return difference is not None and abs(difference) <= (len(self.positions) + 1) // 2

    @property
    def missing_prices(self) -> tuple[str, ...]:
        return tuple(p.instrument_id for p in self.positions if p.price is None and p.quantity)

    @property
    def oldest_price(self) -> date | None:
        dates = [p.price_date for p in self.positions if p.price_date]
        return min(dates) if dates else None

    @property
    def weighted_expense_ratio(self) -> Decimal | None:
        known = [p for p in self.positions if p.expense_ratio is not None and p.value_minor]
        total = sum(p.value_minor for p in known)
        if not total:
            return None
        weighted = sum(((p.expense_ratio or Decimal(0)) * p.value_minor for p in known), Decimal(0))
        return (weighted / total).quantize(_RATE, ROUND_HALF_EVEN)

    def allocation(self) -> list[ClassAllocation]:
        total = self.value_minor
        classes: dict[str, list] = {}
        for p in self.positions:
            entry = classes.setdefault(p.asset_class, [0, None])
            entry[0] += p.value_minor
            if p.target_weight is not None:
                entry[1] = (entry[1] or Decimal(0)) + p.target_weight
        return [
            ClassAllocation(
                asset_class=name,
                value_minor=value,
                weight=(Decimal(value) / total).quantize(_RATE, ROUND_HALF_EVEN) if total else None,
                target=target,
            )
            for name, (value, target) in sorted(classes.items(), key=lambda c: -c[1][0])
        ]


def portfolios(
    positions: Iterable[PositionRow], balances: dict[str, tuple[int, date]]
) -> list[AccountPortfolio]:
    by_account: dict[str, list[PositionRow]] = {}
    for p in positions:
        by_account.setdefault(p.account_id, []).append(p)
    result = []
    for account_id, rows in by_account.items():
        balance = balances.get(account_id)
        result.append(
            AccountPortfolio(
                account_id=account_id,
                positions=tuple(sorted(rows, key=lambda p: (p.asset_class, -p.value_minor))),
                balance_minor=balance[0] if balance else None,
                balance_date=balance[1] if balance else None,
            )
        )
    return result


@dataclass(frozen=True)
class Backtest:
    """Today's units valued at past month-end prices (CHF)."""

    points: tuple[tuple[date, int], ...]  # (latest price date of the month, value), oldest first
    limited_by: str | None  # the instrument whose history starts last, if it set the start


def backtest(units: dict[str, Decimal], history: dict[str, list[tuple[date, Decimal]]]) -> Backtest:
    """Value ``units`` in every month in which each instrument has a price (its last one in
    that month). Months before an instrument's first price are left out, not valued without
    it."""
    held = {i: q for i, q in units.items() if q}
    monthly: dict[str, dict[str, tuple[date, Decimal]]] = {}
    for instrument_id in held:
        months: dict[str, tuple[date, Decimal]] = {}
        for day, price in history.get(instrument_id, []):
            months[month_text(day)] = (day, price)
        monthly[instrument_id] = months
    if not held or any(not months for months in monthly.values()):
        return Backtest((), None)
    firsts = {i: min(months) for i, months in monthly.items()}
    start = max(firsts.values())
    every = sorted({m for months in monthly.values() for m in months if m >= start})
    points = []
    for month in every:
        if not all(month in monthly[i] for i in held):
            continue
        day = max(monthly[i][month][0] for i in held)
        value = sum(held[i] * monthly[i][month][1] for i in held)
        points.append((day, round_to_minor(value)[0]))
    earliest = min(firsts.values())
    limited = max(firsts, key=lambda i: firsts[i]) if start > earliest else None
    return Backtest(tuple(points), limited)


# --- Trades: money in and out, and value change ---------------------------------------------


@dataclass(frozen=True)
class Trade:
    """A buy (units > 0, cash in) or sell (units < 0, cash out) recorded in the app."""

    id: str
    account_id: str
    instrument_id: str
    trade_date: date
    units: Decimal
    cash_minor: int  # CHF put in (+, cost of a buy) or taken out (-, proceeds of a sale)
    cost_basis_change_minor: int
    imported: bool = False  # from a transaction list: the position was left as it was


@dataclass(frozen=True)
class TradeDay:
    """The trades of one day, netted: what went in less what came out."""

    day: date
    trades: tuple[Trade, ...]

    @property
    def bought_minor(self) -> int:
        return sum(t.cash_minor for t in self.trades if t.cash_minor > 0)

    @property
    def sold_minor(self) -> int:
        return -sum(t.cash_minor for t in self.trades if t.cash_minor < 0)

    @property
    def net_minor(self) -> int:
        """+ money in, - money out."""
        return self.bought_minor - self.sold_minor


def trades_by_day(trades: Sequence[Trade]) -> list[TradeDay]:
    """One line per trade day, oldest first."""
    days: dict[date, list[Trade]] = {}
    for t in sorted(trades, key=lambda t: t.trade_date):
        days.setdefault(t.trade_date, []).append(t)
    return [TradeDay(day, tuple(found)) for day, found in days.items()]


@dataclass(frozen=True)
class PeriodSplit:
    """A balance change split into money in or out and value change.

    The return is Modified Dietz: the value change over the starting balance plus each flow
    weighted by the share of the period it was invested."""

    start: date
    end: date
    start_minor: int
    end_minor: int
    net_flow_minor: int  # buys - sales
    bought_minor: int
    sold_minor: int  # proceeds, positive
    weighted_capital_minor: int

    @property
    def value_change_minor(self) -> int:
        return self.end_minor - self.start_minor - self.net_flow_minor

    @property
    def value_return(self) -> Decimal | None:
        if self.weighted_capital_minor <= 0:
            return None
        return Decimal(self.value_change_minor) / Decimal(self.weighted_capital_minor)


def split_period(
    start: date, end: date, start_minor: int, end_minor: int, trades: Iterable[Trade]
) -> PeriodSplit:
    """Trades after ``start`` up to and including ``end`` are this period's flows."""
    length = (end - start).days
    inside = [t for t in trades if start < t.trade_date <= end]
    weighted = Decimal(start_minor)
    for t in inside:
        share = Decimal((end - t.trade_date).days) / length if length else Decimal(0)
        weighted += t.cash_minor * share
    return PeriodSplit(
        start,
        end,
        start_minor,
        end_minor,
        sum(t.cash_minor for t in inside),
        sum(t.cash_minor for t in inside if t.cash_minor > 0),
        -sum(t.cash_minor for t in inside if t.cash_minor < 0),
        int(weighted.to_integral_value()),
    )


UNIT_PLACES = Decimal("0.001")  # key4 fund units are kept to three decimals
RULE_TOLERANCE = Decimal("0.0001")


@dataclass(frozen=True)
class RulePart:
    """One fund's share of a purchase made by the account's allocation rule."""

    instrument_id: str
    cost_minor: int
    units: Decimal


def split_by_rule(
    amount_minor: int, rule: list[tuple[str, Decimal, Decimal, bool]]
) -> tuple[list[RulePart], int]:
    """Split money put into an account by its allocation rule (the positions' target
    weights; new money only, nothing is rebalanced).

    ``rule``: (instrument, weight, CHF price, whole units only). The weights add up to 1.
    Each fund gets weight x amount (in centimes, the last fund takes the rounding) and
    units = its money / price, down to 0.001 unit. A fund bought in whole units only (an
    ETF) gets whole units; what they leave is returned as cash, kept in the account.
    Returns (the parts with units, the cash left).
    """
    if amount_minor <= 0:
        raise ValueError("The amount to invest must be positive.")
    if not rule:
        raise ValueError("This account has no allocation rule.")
    if abs(sum(w for _, w, _, _ in rule) - 1) > RULE_TOLERANCE:
        raise ValueError("The allocation rule does not add up to 100 %.")
    parts: list[RulePart] = []
    cash = 0
    given = 0
    for index, (instrument_id, weight, price, whole) in enumerate(rule):
        if price <= 0:
            raise ValueError(f"No price for {instrument_id}.")
        money = (
            amount_minor - given
            if index == len(rule) - 1
            else int((amount_minor * weight).to_integral_value(ROUND_HALF_EVEN))
        )
        given += money
        if whole:
            units = (from_minor(money) / price).to_integral_value(ROUND_DOWN)
            cost = round_to_minor(units * price)[0]
            cash += money - cost
        else:
            units = (from_minor(money) / price).quantize(UNIT_PLACES, ROUND_DOWN)
            cost = money
        if units > 0:
            parts.append(RulePart(instrument_id, cost, units))
        else:
            cash += cost
    return parts, cash
