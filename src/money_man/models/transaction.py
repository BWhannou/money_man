"""Recorded transaction domain model."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional


@dataclass(frozen=True)
class Transaction:
    id: str
    account_id: str
    transaction_date: date
    amount: Decimal
    direction: str
    category: Optional[str] = None
    description: Optional[str] = None
    fingerprint: Optional[str] = None
