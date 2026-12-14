"""Positions valued at their latest price, allocation versus target, and reconciliation with
the balance sheet (ROADMAP.md Phase 4).

value       = quantity x latest CHF price (rounded to the centime once per position)
gain        = value - cost basis
allocation  = value of an asset class / value of the account's positions
target      = sum of the target weights of the class's positions (weights are shares of the
              account's portfolio; they need not add up to 1)
difference  = positions total - the account's latest balance-sheet balance
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal

from ..models.money import round_to_minor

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
        return tuple(p.instrument_id for p in self.positions if p.price is None)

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
