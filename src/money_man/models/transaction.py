"""Recorded transaction domain model."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class Transaction:
    id: str
    account_id: str
    transaction_date: date
    amount: Decimal
    direction: str
    category: str | None = None
    description: str | None = None
    fingerprint: str | None = None
