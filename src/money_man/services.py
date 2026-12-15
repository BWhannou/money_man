"""Operations that combine storage and calculations, shared by the app and the CLI."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from .data.equity_import import INSTRUMENT_ID
from .data.portfolio_store import WITHHOLDING_KEY
from .data.repository import Repository, StoredFlow
from .engine.budget import MonthSummary, TransferMove, monthly_summary
from .engine.cash_flow import FlowEstimate, attach_exact_flows, estimate_flows
from .engine.cash_flow_statement import PeriodInputs, Statement, add, statement
from .engine.equity import (
    DEFAULT_WITHHOLDING,
    CycleResult,
    Exposure,
    VestingEvent,
    analyse_cycles,
    exposure,
    measured_withholding,
    vesting_calendar,
)
from .engine.fixed_costs import SPENDING, TAX
from .engine.loan import schedule
from .engine.portfolio import AccountPortfolio, portfolios
from .engine.real_estate import Operation, operation
from .engine.structure import (
    AllocationLine,
    Bucket,
    Composition,
    Ratios,
    YearChange,
    allocation,
    composition_history,
    liquidity,
    ratios,
    yearly_changes,
)
from .models.account import AccountSide
from .models.equity_plan import EquityPlanSale
from .models.money import round_to_minor


def compute_flows(repository: Repository) -> list[FlowEstimate]:
    flows = estimate_flows(
        repository.entry_rows(), repository.list_transfers(), repository.list_accounts()
    )
    coverage = repository.statement_coverage()
    if not coverage:
        return flows
    transactions = (
        (t.account_id, t.transaction_date, t.signed_minor, t.transfer_id is not None)
        for t in repository.list_transactions()
    )
    return attach_exact_flows(flows, transactions, coverage)


def refresh_estimated_flows(repository: Repository) -> list[FlowEstimate]:
    """Recompute every estimated flow and store it for review. Call after any change."""
    flows = compute_flows(repository)
    snapshot_ids = {s.snapshot_date: s.id for s in repository.list_snapshots()}
    repository.replace_estimated_flows(
        StoredFlow(
            account_id=f.account_id,
            from_snapshot_id=snapshot_ids[f.from_date],
            to_snapshot_id=snapshot_ids[f.to_date],
            balance_change_minor=f.balance_change_minor,
            transfer_net_minor=f.transfer_net_minor,
            valuation_change_minor=f.valuation_change_minor,
            external_flow_minor=f.external_flow_minor,
            confidence=f.confidence,
            exact_flow_minor=f.exact_flow_minor,
        )
        for f in flows
    )
    return flows


def month_summary(repository: Repository, month: str) -> MonthSummary:
    """Income, expenses, budget versus actual, saving and investment rate for one month."""
    categories = {c.id: (c.name, c.kind) for c in repository.list_categories()}
    budgets = [(b.category_id, b.month, b.amount_minor) for b in repository.list_budgets()]
    types = {a.id: a.account_type for a in repository.list_accounts()}
    moves = [
        TransferMove(
            t.transfer_date, types[t.from_account_id], types[t.to_account_id], t.amount_minor
        )
        for t in repository.list_transfers()
    ]
    return monthly_summary(
        month, repository.list_transactions(month=month), categories, budgets, moves
    )


# --- Investments and equity plan ---------------------------------------------------------------

LIQUID_TYPES = frozenset(
    {"cash", "savings", "investment", "brokerage", "employee_equity", "credit_card"}
)


def latest_balances(repository: Repository) -> dict[str, tuple[int, date]]:
    """Each account's most recent balance-sheet amount and its date."""
    latest: dict[str, tuple[int, date]] = {}
    for row in repository.entry_rows():
        latest[row.account_id] = (row.amount_minor, row.snapshot_date)
    return latest


def account_portfolios(repository: Repository) -> list[AccountPortfolio]:
    return portfolios(repository.list_positions(), latest_balances(repository))


@dataclass(frozen=True)
class EquitySummary:
    price: Decimal | None
    price_date: date | None
    withholding: Decimal  # used for unvested cycles
    withholding_measured: Decimal | None
    withholding_overridden: bool
    cycles: list[CycleResult]
    calendar: list[VestingEvent]
    exposure: Exposure | None
    account_id: str | None
    outstanding_shares: int
    sales: list[EquityPlanSale] = field(default_factory=list)

    @property
    def plan_value_minor(self) -> int | None:
        """Value of the purchased shares still in the plan at the latest price."""
        if self.price is None:
            return None
        return round_to_minor(self.price * self.outstanding_shares)[0]


def equity_summary(repository: Repository, as_of: date | None = None) -> EquitySummary:
    purchases, awards = repository.equity_plan()
    sales = repository.equity_sales()
    lots = [lot for sale in sales for lot in sale.lots]
    quote = repository.latest_price(INSTRUMENT_ID)
    price, price_date = quote if quote else (None, None)
    measured = measured_withholding(awards)
    stored = repository.get_setting(WITHHOLDING_KEY)
    withholding = Decimal(stored) if stored else (measured or DEFAULT_WITHHOLDING)
    day = as_of or date.today()
    account_id = repository.equity_account_id()
    cycles = calendar = []
    exposure_ = None
    if price is not None and (purchases or awards):
        cycles = analyse_cycles(purchases, awards, price, day, withholding, lots)
        calendar = vesting_calendar(purchases, awards, price, day, withholding)
        balances = latest_balances(repository)
        accounts = {a.id: a for a in repository.list_accounts()}
        net_worth = liquid = 0
        for account_id_, (amount, _) in balances.items():
            account = accounts[account_id_]
            signed = amount if account.side == AccountSide.ASSET else -amount
            net_worth += signed
            if account.account_type in LIQUID_TYPES:
                liquid += signed
        owned = balances.get(account_id, (0, day))[0] if account_id else 0
        exposure_ = exposure(awards, price, owned, net_worth, liquid, withholding)
    return EquitySummary(
        price=price,
        price_date=price_date,
        withholding=withholding,
        withholding_measured=measured,
        withholding_overridden=stored is not None,
        cycles=cycles,
        calendar=calendar,
        exposure=exposure_,
        account_id=account_id,
        outstanding_shares=sum(p.outstanding_quantity for p in purchases),
        sales=sales,
    )


# --- Real estate ---------------------------------------------------------------------------------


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


# --- Cash flow statement -----------------------------------------------------------------------


def _by_name(pairs: Iterable[tuple[str, int]]) -> tuple[tuple[str, int], ...]:
    totals: dict[str, int] = {}
    for name, amount in pairs:
        totals[name] = totals.get(name, 0) + amount
    return tuple(totals.items())


def month_inputs(repository: Repository, month: str) -> PeriodInputs:
    """Everything the cash flow statement needs for one month (YYYY-MM)."""
    slips = [s for s in repository.payslips() if s.month.isoformat()[:7] == month]
    scpi = sum(
        r.chf_minor for r in repository.income_receipts() if r.receipt_date.isoformat()[:7] == month
    )
    summary = month_summary(repository, month)
    spending = tuple(
        (line.name, line.actual_minor) for line in summary.lines if line.kind == "expense"
    )
    interest = principal = 0
    for loan in repository.loans():
        quote = repository.fx_rate(loan.currency)
        if quote is None:
            continue
        for row in schedule(loan.terms):
            if row.due_date.isoformat()[:7] != month or row.deferred:
                continue
            interest += round_to_minor((row.interest + row.insurance) * quote[0])[0]
            principal += round_to_minor(row.principal * quote[0])[0]
    buys = sum(
        t.cash_minor for t in repository.list_trades() if t.trade_date.isoformat()[:7] == month
    )
    due = [c for c in repository.fixed_costs() if c.due(month)]
    return PeriodInputs(
        payslip_count=len(slips),
        gross_minor=sum(s.gross_minor for s in slips),
        social_excl_pension_minor=sum(s.social_excl_pension_minor for s in slips),
        tax_minor=sum(s.tax_minor for s in slips),
        pension_minor=sum(s.pension_minor for s in slips),
        equity_minor=sum(s.equity_minor for s in slips),
        other_deductions_minor=sum(s.other_minor for s in slips),
        net_pay_minor=sum(s.net_pay_minor for s in slips),
        scpi_minor=scpi,
        other_income_minor=sum(
            line.actual_minor
            for line in summary.lines
            if line.kind == "income" and line.category_id is not None
        ),
        uncategorized_inflow_minor=sum(
            line.actual_minor
            for line in summary.lines
            if line.kind == "income" and line.category_id is None
        ),
        spending=spending,
        fixed=_by_name((c.name, c.amount_minor) for c in due if c.kind == SPENDING),
        ordinary_tax_minor=sum(c.amount_minor for c in due if c.kind == TAX),
        loan_interest_insurance_minor=interest,
        loan_principal_minor=principal,
        net_buys_minor=buys,
    )


@dataclass(frozen=True)
class CashFlowView:
    month: str
    month_inputs: PeriodInputs
    year_inputs: PeriodInputs  # January to ``month``
    year_months: int

    @property
    def month_statement(self) -> Statement:
        return statement(self.month_inputs)

    @property
    def year_statement(self) -> Statement:
        return statement(self.year_inputs)


def cash_flow_view(repository: Repository, month: str) -> CashFlowView:
    year, number = month[:4], int(month[5:7])
    months = [f"{year}-{m:02d}" for m in range(1, number + 1)]
    inputs = [month_inputs(repository, m) for m in months]
    return CashFlowView(month, inputs[-1], add(inputs), len(months))


def cash_flow_months(repository: Repository) -> list[str]:
    """Months with transactions, a payslip or an income receipt."""
    months = set(repository.transaction_months())
    months |= {s.month.isoformat()[:7] for s in repository.payslips()}
    months |= {r.receipt_date.isoformat()[:7] for r in repository.income_receipts()}
    return sorted(months, reverse=True)


# --- Monthly update --------------------------------------------------------------------------


@dataclass(frozen=True)
class Suggestion:
    """A balance the app can compute, and how."""

    amount_minor: int
    source: str


def _price_note(price: Decimal, day: date | None) -> str:
    return f"CHF {price}" + (f" of {day}" if day else "")


def suggested_balances(repository: Repository, on: date | None = None) -> dict[str, Suggestion]:
    """Balances computed from what the app knows: investment positions at their latest
    prices, real-estate holdings and loans, and the employer shares still in the plan."""
    day = on or date.today()
    found: dict[str, Suggestion] = {}
    for portfolio in account_portfolios(repository):
        held = [p for p in portfolio.positions if p.quantity]
        priced = [p for p in held if p.price is not None]
        if priced and len(priced) == len(held):  # a missing price would understate it
            dates = [p.price_date for p in priced if p.price_date]
            source = f"{len(priced)} positions at their prices"
            found[portfolio.account_id] = Suggestion(
                portfolio.value_minor, source + (f" (latest {max(dates)})" if dates else "")
            )
    for view in real_estate_summary(repository, day):
        op = view.operation
        if op.value_chf_minor is not None:
            found[op.holding.account_id] = Suggestion(
                op.value_chf_minor, "holding value less haircut, at the EUR/CHF rate"
            )
        if op.loan is not None and op.loan_chf_minor is not None:
            found[op.loan.account_id] = Suggestion(op.loan_chf_minor, "loan schedule")
    account_id = repository.equity_account_id()
    quote = repository.latest_price(INSTRUMENT_ID)
    if account_id and quote:
        purchases, _ = repository.equity_plan()
        shares = sum(p.outstanding_quantity for p in purchases)
        found[account_id] = Suggestion(
            round_to_minor(quote[0] * shares)[0],
            f"{shares} shares in the plan at {_price_note(*quote)}",
        )
    return found


# --- Balance-sheet structure (Overview charts) -------------------------------------------------


@dataclass(frozen=True)
class StructureSummary:
    history: list[Composition]
    years: list[YearChange]
    buckets: list[Bucket]
    allocation: list[AllocationLine]
    ratios: Ratios

    @property
    def latest(self) -> Composition:
        return self.history[-1]


def average_spending(repository: Repository, months: int = 12) -> list[int]:
    """Expenses of the last complete months that have transactions (newest first)."""
    current = date.today().strftime("%Y-%m")
    recent = [m for m in repository.transaction_months() if m < current][:months]
    return [month_summary(repository, m).expense_minor for m in recent]


def structure_summary(repository: Repository) -> StructureSummary | None:
    rows = repository.entry_rows()
    history = composition_history(rows)
    if not history:
        return None
    latest = history[-1]
    accounts = {a.id: (a.side, a.account_type) for a in repository.list_accounts()}
    balances = {
        r.account_id: r.amount_minor for r in rows if r.snapshot_date == latest.snapshot_date
    }
    positions: dict[str, list[tuple[str, int]]] = {}
    for p in repository.list_positions():
        if p.price is not None:
            positions.setdefault(p.account_id, []).append((p.asset_class, p.value_minor))
    restricted: list[tuple[date, int]] = []
    equity = equity_summary(repository, latest.snapshot_date)
    if equity.price is not None:
        for event in equity.calendar:
            if event.restricted_shares:
                restricted.append(
                    (event.vest_date, round_to_minor(equity.price * event.restricted_shares)[0])
                )
    buckets = liquidity(latest, restricted)
    return StructureSummary(
        history=history,
        years=yearly_changes(history),
        buckets=buckets,
        allocation=allocation(accounts, balances, positions),
        ratios=ratios(latest, buckets, average_spending(repository)),
    )
