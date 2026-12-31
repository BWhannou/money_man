"""Where the next franc goes (ROADMAP Phase 5d slice 7, docs/finance.md): the same amount
put in five places, and what each is worth at the end of the Freedom target year. It
compares and never ranks. Pure: amounts in centimes in and out."""

from dataclasses import dataclass
from decimal import Decimal

FREE, RETIREMENT, GOOD = "not locked", "retirement", "for good"


@dataclass(frozen=True)
class LoanConditions:
    """Early repayment, as typed from the contract, in the loan's currency."""

    free: Decimal  # repaid within 12 months without a penalty
    penalty: Decimal  # above it, the most the lender may ask: 0.01 = 1 % of the amount


@dataclass(frozen=True)
class Use:
    name: str
    detail: str
    tax_saved_minor: int | None  # None: not known
    values_minor: tuple[int, ...] | None  # pessimistic, baseline, optimistic; None: no figure
    locked: str
    freedom: str  # what of it counts for Financial Freedom


def grow(minor: float, rate: float, years: float) -> int:
    return round(minor * (1 + rate) ** years)


def repayment_penalty(amount: Decimal, conditions: LoanConditions) -> Decimal:
    """At most: the lender may ask less, or nothing. Nothing else repaid in the 12 months."""
    return amount * conditions.penalty if amount > conditions.free else Decimal(0)


def _run(balance: Decimal, payment: Decimal, rate: Decimal) -> tuple[int, Decimal]:
    months, interest = 0, Decimal(0)
    while balance > Decimal("0.005"):
        due = balance * rate
        if payment <= due:
            raise ValueError("the payment does not cover the interest")
        balance -= min(payment - due, balance)
        interest += due
        months += 1
    return months, interest


def repaid_early(
    balance: Decimal, payment: Decimal, monthly_rate: Decimal, amount: Decimal
) -> tuple[int, Decimal]:
    """Months gained and interest saved by repaying ``amount`` now, the payment unchanged."""
    months, interest = _run(balance, payment, monthly_rate)
    fewer, less = _run(balance - amount, payment, monthly_rate)
    return months - fewer, interest - less
