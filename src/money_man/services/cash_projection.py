"""The cash account projected over 12 months (docs/cash_projection.md)."""

from collections.abc import Sequence
from datetime import date

from ..data.repository import Repository
from ..engine.cash_projection import (
    LoanAccountProjection,
    Pay,
    PlannedFlow,
    Projection,
    add_months,
    project,
    project_loan_account,
)
from ..engine.loan import schedule
from ..models.money import round_to_minor
from ..models.month import Month
from .spending_pace import spending_pace

PROJECTION_ACCOUNT_KEY = "cash_projection.account_id"
LOAN_ACCOUNT_KEY = "cash_projection.loan_account_id"  # the account paying the SCPI loan


def card_spending_by_month(repository: Repository, projects_only: bool = False) -> dict[Month, int]:
    """The credit cards' spending per month: purchases less refunds; repayments, transfers
    and other excluded rows left out. ``projects_only``: the part linked to a project."""
    cards = {a.id for a in repository.list_accounts() if a.account_type == "credit_card"}
    totals: dict[Month, int] = {}
    for t in repository.list_transactions():
        if projects_only and not t.project_id:
            continue
        if t.account_id in cards and t.bucket == "expense":
            month = Month.of(t.transaction_date)
            totals[month] = totals.get(month, 0) - t.signed_minor
    return totals


def projection_account(repository: Repository) -> str | None:
    """The account projected: the one chosen, else the first active cash account."""
    chosen = repository.get_setting(PROJECTION_ACCOUNT_KEY)
    accounts = [a for a in repository.list_accounts() if a.active and a.side == "asset"]
    if chosen and any(a.id == chosen for a in accounts):
        return chosen
    cash = [a for a in accounts if a.account_type == "cash"]
    return cash[0].id if cash else None


def loan_account_projection(
    repository: Repository, account_id: str, start: date, end: date
) -> LoanAccountProjection | None:
    """The account paying the SCPI loan, from its latest snapshot (else 0 on ``start``):
    the schedule's instalments at the latest exchange rate, and the SCPI distributions of
    the past 12 months repeated a year later (actual ones after the start as entered)."""
    instalments: list[tuple[date, int]] = []
    for loan in repository.loans():
        quote = repository.fx_rate(loan.currency)
        if quote is None:
            continue
        for row in schedule(loan.terms):
            if not row.deferred:
                instalments.append((row.due_date, round_to_minor(row.total_paid * quote[0])[0]))
    if not instalments:
        return None
    snapshot = repository.latest_balance(account_id)
    begin, balance = snapshot if snapshot else (start, 0)
    receipts = repository.income_receipts()
    year_before = add_months(begin, -12)
    distributions = [(r.receipt_date, r.chf_minor) for r in receipts if r.receipt_date > begin]
    distributions += [
        (add_months(r.receipt_date, 12), r.chf_minor)
        for r in receipts
        if year_before < r.receipt_date <= begin
    ]
    name = repository.get_account(account_id).name
    return project_loan_account(name, begin, balance, end, instalments, distributions)


def cash_projection(
    repository: Repository,
    account_id: str,
    today: date | None = None,
    planned: Sequence[PlannedFlow] | None = None,
) -> Projection | None:
    """The account's projection from its latest snapshot; None without a snapshot.
    ``planned``: other planned payments than the recorded ones, to see their effect."""
    start = repository.latest_balance(account_id)
    if start is None:
        return None
    loan_account = repository.get_setting(LOAN_ACCOUNT_KEY)
    loan = (
        loan_account_projection(repository, loan_account, start[0], add_months(start[0], 12))
        if loan_account and loan_account != account_id
        else None
    )
    pays = [
        Pay(Month.of(s.month), s.pay_date, s.net_pay_minor, s.tax_minor)
        for s in repository.payslips()
    ]
    pace = spending_pace(repository, today)
    # A planned payment whose card line is in is part of the card's bill.
    flows = repository.planned_flows() if planned is None else planned
    return project(
        start[0],
        start[1],
        today or date.today(),
        pays,
        repository.fixed_costs(),
        card_spending_by_month(repository),
        [f for f in flows if not f.on_statement],
        loan=loan,
        card_one_off=card_spending_by_month(repository, projects_only=True),
        card_ahead=(Month(pace.year, 1), pace.monthly_minor) if pace else None,
    )


def monthly_outflows(repository: Repository) -> int | None:
    """One month of outflows, as the Cash projection's reserve: the next 12 months' fixed
    costs, tax, card bills and loan-account top-ups, over 12; None without a projection."""
    account_id = projection_account(repository)
    projection = cash_projection(repository, account_id) if account_id else None
    return projection.reserve_minor if projection else None
