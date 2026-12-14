"""Account domain model."""

from dataclasses import dataclass
from enum import StrEnum

BASE_CURRENCY = "CHF"


class AccountSide(StrEnum):
    ASSET = "asset"
    LIABILITY = "liability"


@dataclass(frozen=True)
class Account:
    id: str
    name: str
    side: AccountSide
    account_type: str
    currency: str = BASE_CURRENCY
    active: bool = True
    institution: str | None = None

    def __post_init__(self) -> None:
        # Single-currency assumption (ROADMAP.md section 1): foreign holdings are entered
        # at their CHF value. The column is kept so multi-currency can be added later.
        if self.currency != BASE_CURRENCY:
            raise ValueError(
                f"account {self.id!r}: only {BASE_CURRENCY} is supported, got {self.currency!r}"
            )
