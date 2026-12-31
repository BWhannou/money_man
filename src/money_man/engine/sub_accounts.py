"""An account kept as sub-accounts at the bank (the two UBS 3a accounts behind "Pillar 3a
(UBS)"): its units grow month by month from the standing order, and once a year the bank's
transaction lists check them (docs/pillar3a.md).

- A standing order paid in month M buys on the 1st of M+1: its units count from that day,
  at the price on or before it, split by the account's rule.
- The check: the units confirmed last time + what each list bought, sold and reinvested
  since = the units the lists imply, fund by fund and sub-account by sub-account.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from ..models.month import Month

UNITS = Decimal("0.001")  # UBS counts fund units to 3 decimals


@dataclass(frozen=True)
class Increment:
    day: date  # the purchase day: the 1st of the month after the payment
    instrument_id: str
    units: Decimal
    amount_minor: int
    price: Decimal


def increments(
    paid: Iterable[tuple[Month, int]],
    weights: dict[str, Decimal],
    price_on: Callable[[str, date], Decimal | None],
    after: Month,
    today: date,
) -> tuple[list[Increment], Month]:
    """The purchases of the months after ``after`` whose 1st has come by ``today``, from the
    payments (month paid, CHF centimes); and the last month they reach. A month without a
    price stops there (it is tried again later)."""
    by_month: dict[Month, int] = {}
    for month, amount in paid:
        by_month[month + 1] = by_month.get(month + 1, 0) + amount
    total = sum(weights.values(), Decimal(0))
    found: list[Increment] = []
    reached = after
    month = after + 1
    while month.first_day <= today:
        amount = by_month.get(month, 0)
        if amount and total > 0:
            parts: list[Increment] = []
            for instrument_id, weight in sorted(weights.items()):
                share = round(Decimal(amount) * weight / total)
                price = price_on(instrument_id, month.first_day)
                if price is None or price <= 0:
                    return found, reached
                units = (Decimal(share) / 100 / price).quantize(UNITS, ROUND_HALF_UP)
                parts.append(Increment(month.first_day, instrument_id, units, share, price))
            found += parts
        reached = month
        month = month + 1
    return found, reached


@dataclass(frozen=True)
class FundCheck:
    sub_account: str
    instrument_id: str | None  # None: a fund the app does not have
    name: str
    checked: Decimal  # confirmed at the last check (0 for a fund new in the sub-account)
    traded: Decimal  # bought + reinvested - sold in the list since then
    app: Decimal  # the app's units now (with the monthly estimates)

    @property
    def implied(self) -> Decimal:
        return self.checked + self.traded

    @property
    def gap(self) -> Decimal:
        """What the app's estimate missed: the list's units minus the app's."""
        return self.implied - self.app


@dataclass(frozen=True)
class PurchaseCheck:
    month: Month  # the purchase month
    estimated: Decimal | None  # the app's estimate
    bought: Decimal | None  # the bank's units

    @property
    def gap(self) -> Decimal | None:
        if self.estimated is None or self.bought is None:
            return None
        return self.bought - self.estimated
