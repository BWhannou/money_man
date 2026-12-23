"""Real-estate holdings and their loans."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from ..data.repository import Repository
from ..engine.carry import (
    BalanceEffect,
    CarryYear,
    Receipt,
    balance_effect,
    carry_years,
    rate_on,
)
from ..engine.real_estate import Operation, operation
from .balances import latest_balances


@dataclass(frozen=True)
class RealEstateView:
    operation: Operation
    asset_balance: tuple[int, date] | None  # latest balance-sheet amount of the holding
    loan_balance: tuple[int, date] | None  # latest balance-sheet amount of the loan
    loan_name: str | None

    @property
    def asset_difference_minor(self) -> int | None:
        value = self.operation.value_chf_minor
        if value is None or self.asset_balance is None:
            return None
        return value - self.asset_balance[0]

    @property
    def loan_difference_minor(self) -> int | None:
        loan = self.operation.loan_chf_minor
        if loan is None or self.loan_balance is None:
            return None
        return loan - self.loan_balance[0]


def real_estate_summary(repository: Repository, on: date | None = None) -> list[RealEstateView]:
    day = on or date.today()
    loans = {loan.account_id: loan for loan in repository.loans()}
    balances = latest_balances(repository)
    names = {a.id: a.name for a in repository.list_accounts()}
    views = []
    for holding in repository.real_estate_holdings():
        loan = loans.get(holding.loan_account_id or "")
        quote = repository.fx_rate(holding.currency)
        rate, rate_date = quote if quote else (None, None)
        views.append(
            RealEstateView(
                operation=operation(holding, loan, rate, rate_date, day),
                asset_balance=balances.get(holding.account_id),
                loan_balance=balances.get(loan.account_id) if loan else None,
                loan_name=names.get(loan.account_id) if loan else None,
            )
        )
    return views


DISTRIBUTION = "scpi_distribution"


def fx_series(currency: str) -> str:
    """The monthly history of the currency in CHF (market_history), e.g. "EUR/CHF"."""
    return f"{currency}/CHF"


def fx_symbol(currency: str) -> str:
    """Its Yahoo symbol: CHF per unit of the currency."""
    return f"{currency}CHF=X"


@dataclass(frozen=True)
class Carry:
    currency: str
    reference: Decimal  # the rate at purchase
    reference_month: str
    rate: Decimal  # today's rate, as on the rest of the screen
    years: list[CarryYear]
    balance: BalanceEffect
    history: tuple[str, str]  # first and last month of the rate history


def carry(repository: Repository, view: RealEstateView, on: date | None = None) -> Carry | str:
    """The holding's distributions against its loan's interest and insurance, in CHF, with
    what the exchange rate changed; or why it cannot be shown."""
    op = view.operation
    h = op.holding
    if op.loan is None or not op.loan_rows:
        return "No loan to compare the distributions with."
    if h.currency == "CHF":
        return "In CHF: no exchange rate to account for."
    history = repository.market_history(fx_series(h.currency))
    if not history or op.rate is None:
        return f"No {h.currency}/CHF history yet: fetch it with the button."
    rates = {month: Decimal(str(value)) for month, value in history.items()}
    start = h.purchase_date or op.loan_rows[0].due_date
    month = f"{start:%Y-%m}"
    reference = rate_on(rates, month)
    if reference is None:
        return f"The {h.currency}/CHF history starts after the purchase ({month}): fetch it again."
    receipts = [
        Receipt(r.receipt_date, r.amount, Decimal(r.chf_minor) / 100)
        for r in repository.income_receipts(DISTRIBUTION)
        if r.currency == h.currency
    ]
    years = carry_years(receipts, op.loan_rows, rates, reference, on or date.today())
    loan = op.loan_balance if op.loan_balance is not None else Decimal(0)
    return Carry(
        h.currency,
        reference,
        month,
        op.rate,
        years,
        balance_effect(h.value, loan, op.rate, reference),
        (min(history), max(history)),
    )
