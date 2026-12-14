"""Account domain model."""

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class AccountSide(str, Enum):
    ASSET = "asset"
    LIABILITY = "liability"


@dataclass(frozen=True)
class Account:
    id: str
    name: str
    side: AccountSide
    account_type: str
    currency: str = "CHF"
    active: bool = True
    institution: Optional[str] = None
