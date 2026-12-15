"""Real-estate holdings valued from a unit value (SCPI shares) and a liquidity haircut.

    gross value (currency) = units x unit value          (SCPI: the "valeur de retrait")
    value (currency)       = gross value x (1 - haircut)  (illiquidity: selling takes months)
    value (CHF)            = value x exchange rate (CHF per unit of currency)

The loan financing the holding is valued from its amortization schedule (engine.loan). Equity
in the operation is the holding's value minus the loan; loan-to-value is loan / value.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from ..models.money import round_to_minor
from .loan import LoanMonth, LoanStatus, LoanTerms, schedule, status


@dataclass(frozen=True)
class Holding:
    account_id: str
    name: str
    units: Decimal
    unit_value: Decimal  # in ``currency``
    currency: str
    haircut: Decimal  # 0.055 = 5.5 %
    value_date: date | None = None
    purchase_unit_price: Decimal | None = None
    purchase_date: date | None = None
    loan_account_id: str | None = None

    def __post_init__(self) -> None:
        if self.units < 0 or self.unit_value < 0:
            raise ValueError("units and unit value cannot be negative")
        if not 0 <= self.haircut < 1:
            raise ValueError("the haircut must be between 0 and 100 %")

    @property
    def gross_value(self) -> Decimal:
        return self.units * self.unit_value

    @property
    def value(self) -> Decimal:
        return self.gross_value * (1 - self.haircut)

    @property
    def purchase_cost(self) -> Decimal | None:
        if self.purchase_unit_price is None:
            return None
        return self.units * self.purchase_unit_price


@dataclass(frozen=True)
class Loan:
    account_id: str
    currency: str
    terms: LoanTerms


def to_chf_minor(amount: Decimal, rate: Decimal | None, currency: str) -> int | None:
    if currency == "CHF":
        return round_to_minor(amount)[0]
    if rate is None:
        return None
    return round_to_minor(amount * rate)[0]


@dataclass(frozen=True)
class Operation:
    """One holding with its financing, on a day, in its currency and in CHF."""

    holding: Holding
    loan: Loan | None
    rate: Decimal | None  # CHF per unit of the currency; None when unknown
    rate_date: date | None
    loan_status: LoanStatus | None
    loan_rows: tuple[LoanMonth, ...]

    @property
    def value_chf_minor(self) -> int | None:
        return to_chf_minor(self.holding.value, self.rate, self.holding.currency)

    @property
    def gross_value_chf_minor(self) -> int | None:
        return to_chf_minor(self.holding.gross_value, self.rate, self.holding.currency)

    @property
    def loan_balance(self) -> Decimal | None:
        return self.loan_status.balance if self.loan_status else None

    @property
    def loan_chf_minor(self) -> int | None:
        if self.loan is None or self.loan_status is None:
            return None
        return to_chf_minor(self.loan_status.balance, self.rate, self.loan.currency)

    @property
    def equity(self) -> Decimal | None:
        """Holding value minus the loan, in the holding's currency (same currency only)."""
        if self.loan is None or self.loan_status is None:
            return self.holding.value
        if self.loan.currency != self.holding.currency:
            return None
        return self.holding.value - self.loan_status.balance

    @property
    def loan_to_value(self) -> Decimal | None:
        if self.loan_status is None or self.holding.value <= 0:
            return None
        return (self.loan_status.balance / self.holding.value).quantize(Decimal("0.0001"))

    @property
    def unrealized(self) -> Decimal | None:
        """Value after haircut minus the purchase cost."""
        cost = self.holding.purchase_cost
        return None if cost is None else self.holding.value - cost


def operation(
    holding: Holding, loan: Loan | None, rate: Decimal | None, rate_date: date | None, on: date
) -> Operation:
    rows = tuple(schedule(loan.terms)) if loan else ()
    return Operation(
        holding=holding,
        loan=loan,
        rate=rate,
        rate_date=rate_date,
        loan_status=status(loan.terms, on, list(rows)) if loan else None,
        loan_rows=rows,
    )
