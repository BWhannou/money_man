"""UBS Equity Plus: monthly share purchases and notional matching awards.

Mechanics observed in the portal export (ROADMAP.md section 5):

- shares are bought monthly from salary, whole shares, grouped by plan year;
- each purchase receives 1 notional share per 3 bought, fractional (3 decimals);
- every award of plan year Y vests on 1 March of Y + 3, and the purchased shares are
  restricted until the same date;
- unvested awards receive dividend-equivalent awards each spring;
- at vesting, notional shares are delivered as whole shares net of withholding.

The ratio, vesting delay, and vesting day are parameters so that a change in plan rules needs
no code change.
"""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

DEFAULT_MATCH_RATIO = 3  # purchased shares per notional matching share
DEFAULT_VESTING_YEARS = 3
VESTING_MONTH = 3
VESTING_DAY = 1
AWARD_QUANTITY_STEP = Decimal("0.001")  # the portal reports award quantities to 3 decimals


class AwardKind(StrEnum):
    MATCH = "match"
    DIVIDEND_EQUIVALENT = "dividend_equivalent"
    DELIVERY = "delivery"


class AwardStatus(StrEnum):
    UNVESTED = "unvested"
    VESTED = "vested"
    FORFEITED = "forfeited"


@dataclass(frozen=True)
class EquityPlanPurchase:
    id: str
    account_id: str
    instrument_id: str
    plan_year: int
    purchase_date: date
    quantity: int
    price: Decimal
    restriction_date: date
    outstanding_quantity: int

    def __post_init__(self) -> None:
        if self.quantity <= 0:
            raise ValueError(f"purchase {self.id!r}: quantity must be positive")
        if self.price < 0:
            raise ValueError(f"purchase {self.id!r}: price cannot be negative")
        if not 0 <= self.outstanding_quantity <= self.quantity:
            raise ValueError(f"purchase {self.id!r}: outstanding quantity out of range")
        if self.restriction_date < self.purchase_date:
            raise ValueError(f"purchase {self.id!r}: restricted before it is bought")

    @property
    def cost(self) -> Decimal:
        return self.price * self.quantity

    def is_restricted(self, on: date) -> bool:
        return on < self.restriction_date


@dataclass(frozen=True)
class EquityPlanAward:
    id: str
    account_id: str
    instrument_id: str
    plan_year: int
    kind: AwardKind
    quantity: Decimal
    outstanding_quantity: Decimal
    grant_date: date
    vest_date: date
    status: AwardStatus = AwardStatus.UNVESTED
    purchase_id: str | None = None

    def __post_init__(self) -> None:
        if self.quantity < 0 or not 0 <= self.outstanding_quantity <= self.quantity:
            raise ValueError(f"award {self.id!r}: quantities out of range")
        if self.vest_date < self.grant_date:
            raise ValueError(f"award {self.id!r}: vests before it is granted")
        if self.kind == AwardKind.MATCH and self.purchase_id is None:
            raise ValueError(f"award {self.id!r}: a match must reference its purchase")


def matching_quantity(purchased: int, ratio: int = DEFAULT_MATCH_RATIO) -> Decimal:
    """Notional shares for a purchase: purchased / ratio, to 3 decimals (26 -> 8.667)."""
    if purchased < 0 or ratio <= 0:
        raise ValueError("purchased must be >= 0 and ratio > 0")
    return (Decimal(purchased) / ratio).quantize(AWARD_QUANTITY_STEP, rounding=ROUND_HALF_UP)


def vest_date_for(plan_year: int, years: int = DEFAULT_VESTING_YEARS) -> date:
    """Cliff vesting date shared by every award and purchase of a plan year."""
    return date(plan_year + years, VESTING_MONTH, VESTING_DAY)


def withholding_rate(vested_quantity: Decimal, delivered_quantity: Decimal) -> Decimal:
    """Share of vested notional shares not delivered (tax and charges withheld in shares)."""
    if vested_quantity <= 0:
        raise ValueError("vested quantity must be positive")
    return 1 - delivered_quantity / vested_quantity


class LotSource(StrEnum):
    """Which shares a sale lot came from."""

    PURCHASE = "purchase"  # purchased shares, released at vesting
    DELIVERY = "delivery"  # matching shares delivered at vesting


@dataclass(frozen=True)
class EquityPlanSaleLot:
    """Part of a sale, traced to one plan year: whole shares, net of the sale's fees."""

    sale_id: str
    sale_date: date
    plan_year: int
    source: LotSource
    grant_date: date
    quantity: int
    price: Decimal  # CHF per share, before fees
    net_minor: int  # this lot's share of the net proceeds

    def __post_init__(self) -> None:
        if self.quantity <= 0:
            raise ValueError(f"sale {self.sale_id!r}: lot quantity must be positive")


@dataclass(frozen=True)
class EquityPlanSale:
    id: str
    transaction_ref: str
    sale_date: date
    quantity: int
    price: Decimal
    proceeds_minor: int
    fees_minor: int
    net_minor: int
    lots: tuple[EquityPlanSaleLot, ...] = ()
