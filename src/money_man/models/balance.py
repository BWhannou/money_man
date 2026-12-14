"""Balance snapshot domain models."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .account import AccountSide


@dataclass(frozen=True)
class BalanceEntry:
    account_id: str
    amount: Decimal
    account_side: AccountSide
    source: str = "manual"


@dataclass(frozen=True)
class BalanceSnapshot:
    id: str
    snapshot_date: date
    entries: tuple[BalanceEntry, ...]

    @classmethod
    def create(
        cls,
        snapshot_id: str,
        snapshot_date: date,
        entries: Iterable[BalanceEntry],
    ) -> "BalanceSnapshot":
        return cls(snapshot_id, snapshot_date, tuple(entries))

    def net_worth(self) -> Decimal:
        assets = sum(
            (entry.amount for entry in self.entries if entry.account_side == AccountSide.ASSET),
            start=Decimal("0"),
        )
        liabilities = sum(
            (
                entry.amount
                for entry in self.entries
                if entry.account_side == AccountSide.LIABILITY
            ),
            start=Decimal("0"),
        )
        return assets - liabilities

    def inferred_net_flow(self, previous: "BalanceSnapshot") -> dict[str, Decimal]:
        current = {entry.account_id: entry.amount for entry in self.entries}
        old = {entry.account_id: entry.amount for entry in previous.entries}
        return {
            account_id: current.get(account_id, Decimal("0"))
            - old.get(account_id, Decimal("0"))
            for account_id in current.keys() | old.keys()
        }
