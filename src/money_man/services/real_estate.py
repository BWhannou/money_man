"""Real-estate holdings and their loans."""

from dataclasses import dataclass
from datetime import date

from ..data.repository import Repository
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
