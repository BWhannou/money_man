"""Transfers between the user's own accounts."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class Transfer:
    """Money moved from one own account to another.

    A transfer is never income, spending, or saving: it changes two balances by the same
    amount in opposite directions. A loan repayment from a cash account is a transfer to the
    liability account (only its interest part is an expense).
    """

    id: str
    transfer_date: date
    from_account_id: str
    to_account_id: str
    amount: Decimal
    note: str | None = None
    source: str = "manual"

    def __post_init__(self) -> None:
        if self.amount <= 0:
            raise ValueError(f"transfer {self.id!r}: amount must be positive")
        if self.from_account_id == self.to_account_id:
            raise ValueError(f"transfer {self.id!r}: source and destination are the same")


def transfer_net(transfers: Iterable[Transfer], account_id: str, start: date, end: date) -> Decimal:
    """Net transfers into ``account_id`` with ``start < transfer_date <= end``.

    The interval matches two snapshots: a transfer dated on the opening snapshot is already
    reflected in the opening balance.
    """
    net = Decimal("0")
    for transfer in transfers:
        if not start < transfer.transfer_date <= end:
            continue
        if transfer.to_account_id == account_id:
            net += transfer.amount
        if transfer.from_account_id == account_id:
            net -= transfer.amount
    return net
