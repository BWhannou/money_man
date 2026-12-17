"""Operations that combine storage and calculations, shared by the app and the CLI."""

import json
import statistics
from calendar import monthrange
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from .data.equity_import import INSTRUMENT_ID
from .data.portfolio_store import WITHHOLDING_KEY
from .data.repository import Repository, StoredFlow
from .engine.budget import MonthSummary, TransferMove, monthly_summary
from .engine.cash_flow import FlowEstimate, attach_exact_flows, estimate_flows
from .engine.cash_flow_statement import (
    SAVING_ACCOUNT_TYPES,
    PeriodInputs,
    Statement,
    add,
    statement,
)
from .engine.cash_projection import (
    LoanAccountProjection,
    Pay,
    Projection,
    add_months,
    card_average,
    find_bonus,
    project,
    project_loan_account,
)
from .engine.employer_risk import (
    JobLoss,
    LossOdds,
    StressCase,
    SwitchStats,
    dividend_yield,
    frequency_below,
    loss_odds,
    stress_cases,
    switch_stats,
    unemployment_pay,
    world_in_chf,
)
from .engine.equity import (
    DEFAULT_WITHHOLDING,
    AwardKind,
    AwardStatus,
    CycleResult,
    Exposure,
    VestingEvent,
    analyse_cycles,
    exposure,
    measured_withholding,
    vesting_calendar,
)
from .engine.fixed_costs import SAVING, SPENDING, TAX
from .engine.forecast import (
    BASELINE,
    OPTIMISTIC,
    PESSIMISTIC,
    AccountState,
    ForecastInputs,
    ForecastResult,
    default_method,
    forecast,
    scenario,
)
from .engine.forecast_runs import make_run
from .engine.goals import NEEDS_START, GoalStatus, projected_month, value_of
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
    since = repository.trades_tracked_from()
    tracked = (
        {p.account_id: since for p in repository.list_positions()} if since is not None else {}
    )
    flows = estimate_flows(
        repository.entry_rows(),
        repository.list_transfers(),
        repository.list_accounts(),
        tracked,
        repository.outside_trades(),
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


def saving_accounts(repository: Repository) -> set[str]:
    """The cash and savings accounts: money kept there is saving, elsewhere investment."""
    return {a.id for a in repository.list_accounts() if a.account_type in SAVING_ACCOUNT_TYPES}


def pension_account_id(repository: Repository) -> str | None:
    """The pillar 2 account (valued as a pension fund), where the payslip's and the
    employer's pension contributions go."""
    valuations = repository.account_valuations()
    for account in repository.list_accounts(include_archived=False):
        method, _ = valuations.get(
            account.id, (default_method(account.account_type, account.name), None)
        )
        if method == "pension_2":
            return account.id
    return None


def vested_shares(repository: Repository) -> list[tuple[date, int]]:
    """Each vesting day and the value of the shares delivered then (after the tax withheld in
    shares), at the latest price on or before that day."""
    _, awards = repository.equity_plan()
    delivered: dict[date, Decimal] = {}
    for award in awards:
        if award.kind == AwardKind.DELIVERY and award.status == AwardStatus.VESTED:
            delivered[award.vest_date] = delivered.get(award.vest_date, Decimal(0)) + award.quantity
    if not delivered:
        return []
    prices = repository.price_history([INSTRUMENT_ID])[INSTRUMENT_ID]
    found = []
    for day, quantity in sorted(delivered.items()):
        price = _price_on(prices, day)
        if price is not None:
            found.append((day, round_to_minor(quantity * price)[0]))
    return found


def _price_on(prices: list[tuple[date, Decimal]], day: date) -> Decimal | None:
    """The latest price on or before ``day``; else the first one."""
    before = [price for price_day, price in prices if price_day <= day]
    return before[-1] if before else (prices[0][1] if prices else None)


@dataclass(frozen=True)
class Granted:
    quantity: Decimal  # notional shares: matches and dividend equivalents
    net_minor: int  # after the assumed tax withheld in shares, at the grant-day price
    vest_dates: tuple[date, ...]


def granted_shares(repository: Repository, months: Iterable[str]) -> Granted:
    """Matching shares and dividend equivalents granted in ``months`` (YYYY-MM): contingent
    income, valued at the price on or before each grant day, after the assumed withholding."""
    wanted = set(months)
    _, awards = repository.equity_plan()
    stored = repository.get_setting(WITHHOLDING_KEY)
    withholding = (
        Decimal(stored) if stored else (measured_withholding(awards) or DEFAULT_WITHHOLDING)
    )
    prices = repository.price_history([INSTRUMENT_ID])[INSTRUMENT_ID]
    quantity, value, vests = Decimal(0), Decimal(0), set()
    for award in awards:
        if award.kind == AwardKind.DELIVERY or award.grant_date.isoformat()[:7] not in wanted:
            continue
        quantity += award.quantity
        vests.add(award.vest_date)
        price = _price_on(prices, award.grant_date)
        if price is not None:
            value += award.quantity * price * (1 - withholding)
    return Granted(quantity, round_to_minor(value)[0], tuple(sorted(vests)))


@dataclass(frozen=True)
class Unvested:
    net_minor: int  # after the assumed tax withheld in shares
    gross_minor: int
    first_vest: date


def unvested_shares(repository: Repository, on: date) -> Unvested | None:
    """Matching shares granted but not vested on ``on``, at the latest price: contingent, not
    counted until they vest."""
    events = [e for e in equity_summary(repository, on).calendar if e.vest_date > on and e.notional]
    if not events:
        return None
    return Unvested(
        sum(e.net_minor for e in events),
        sum(e.gross_minor for e in events),
        min(e.vest_date for e in events),
    )


def month_inputs(repository: Repository, month: str) -> PeriodInputs:
    """Everything the cash flow statement needs for one month (YYYY-MM)."""
    saving_ids = saving_accounts(repository)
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
        t.cash_minor
        for t in repository.list_trades()
        if t.trade_date.isoformat()[:7] == month and t.account_id not in saving_ids
    )
    due = [c for c in repository.fixed_costs() if c.due(month)]
    into_saving = [c for c in due if c.kind == SAVING and c.target_account_id in saving_ids]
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
        fixed=_by_name((c.group, c.amount_minor) for c in due if c.kind == SPENDING),
        ordinary_tax_minor=sum(c.amount_minor for c in due if c.kind == TAX),
        fixed_saving_minor=sum(c.amount_minor for c in into_saving),
        fixed_investing_minor=sum(
            c.amount_minor for c in due if c.kind == SAVING and c not in into_saving
        ),
        employer_pension_minor=employer_pension_minor(repository) if slips else 0,
        vested_minor=sum(v for day, v in vested_shares(repository) if day.isoformat()[:7] == month),
        loan_interest_insurance_minor=interest,
        loan_principal_minor=principal,
        net_buys_minor=buys,
    )


@dataclass(frozen=True)
class SavingCheck:
    """The statement's saving against what the balance sheets show was kept: the cash and
    savings accounts less the credit cards, from ``start`` to ``end``."""

    start: date
    end: date
    kept_minor: int  # the change on the balance sheets
    saving_minor: int  # the statement's saving over the months checked

    @property
    def not_explained_minor(self) -> int:
        """> 0: money left cash and savings without being recorded (a transfer to an
        investment not entered, spending the app does not see); < 0: money came in."""
        return self.saving_minor - self.kept_minor


@dataclass(frozen=True)
class CashFlowView:
    month: str
    month_inputs: PeriodInputs
    year_inputs: PeriodInputs  # January to ``year_to``
    year_months: int
    unvested: Unvested | None = None  # at the month's end: contingent, not counted
    granted_month: Granted | None = None  # matching shares granted: contingent, not counted
    granted_year: Granted | None = None
    month_check: SavingCheck | None = None  # the statement's saving against the balance sheets
    year_check: SavingCheck | None = None
    year_to: str = ""  # the year column's last month: ``month``, or the last with a payslip

    @property
    def incomplete(self) -> bool:
        """The month has no payslip yet: its costs are in, its income is not."""
        return self.month_inputs.payslip_count == 0

    @property
    def month_statement(self) -> Statement:
        return statement(self.month_inputs)

    @property
    def year_statement(self) -> Statement:
        return statement(self.year_inputs)


def saving_check(
    repository: Repository, months: list[str], saving_minor: int, whole_start: bool = False
) -> SavingCheck | None:
    """Check ``saving_minor``, the statement's saving over ``months`` (consecutive YYYY-MM),
    against the balance sheets: the latest one of the last month, and the latest one before
    the first month (``whole_start``: any; else it must be in the month before). None when
    either is missing."""
    saving_ids = saving_accounts(repository)
    cards = {a.id for a in repository.list_accounts() if a.account_type == "credit_card"}
    first = date.fromisoformat(months[0] + "-01")
    before = add_months(first, -1)
    starts = [s for s in _snapshot_values(repository) if s[0] < first]
    ends = [s for s in _snapshot_values(repository) if s[0].isoformat()[:7] == months[-1]]
    if not starts or not ends or (not whole_start and starts[-1][0] < before):
        return None

    def kept(balances: dict[str, int]) -> int:
        return sum(v for k, v in balances.items() if k in saving_ids) - sum(
            v for k, v in balances.items() if k in cards
        )

    start, end = starts[-1], ends[-1]
    return SavingCheck(start[0], end[0], kept(end[1]) - kept(start[1]), saving_minor)


def cash_flow_view(repository: Repository, month: str) -> CashFlowView:
    year, number = month[:4], int(month[5:7])
    months = [f"{year}-{m:02d}" for m in range(1, number + 1)]
    inputs = [month_inputs(repository, m) for m in months]
    # The year column stops at the last month with a payslip: a month whose payslip is not
    # in yet has its costs without its income.
    k = len(months)
    if any(i.payslip_count for i in inputs):
        while k > 1 and inputs[k - 1].payslip_count == 0:
            k -= 1
    year_inputs = add(inputs[:k])
    last = monthrange(int(year), number)[1]
    unvested = unvested_shares(repository, date(int(year), number, last))
    month_saving = statement(inputs[-1]).saving_minor
    return CashFlowView(
        month,
        inputs[-1],
        year_inputs,
        k,
        unvested,
        granted_shares(repository, [month]),
        granted_shares(repository, months[:k]),
        saving_check(repository, [month], month_saving) if inputs[-1].payslip_count else None,
        saving_check(repository, months[:k], statement(year_inputs).saving_minor, whole_start=True),
        months[k - 1],
    )


def cash_flow_months(repository: Repository) -> list[str]:
    """Months with transactions, a payslip or an income receipt."""
    months = set(repository.transaction_months())
    months |= {s.month.isoformat()[:7] for s in repository.payslips()}
    months |= {r.receipt_date.isoformat()[:7] for r in repository.income_receipts()}
    return sorted(months, reverse=True)


# --- Cash projection ---------------------------------------------------------------------------

PROJECTION_ACCOUNT_KEY = "cash_projection.account_id"
LOAN_ACCOUNT_KEY = "cash_projection.loan_account_id"  # the account paying the SCPI loan


def card_spending_by_month(repository: Repository) -> dict[str, int]:
    """The credit cards' spending per month: purchases less refunds; repayments, transfers
    and other excluded rows left out."""
    cards = {a.id for a in repository.list_accounts() if a.account_type == "credit_card"}
    totals: dict[str, int] = {}
    for t in repository.list_transactions():
        if t.account_id in cards and t.bucket == "expense":
            month = t.transaction_date.isoformat()[:7]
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
    repository: Repository, account_id: str, today: date | None = None
) -> Projection | None:
    """The account's projection from its latest snapshot; None without a snapshot."""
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
        Pay(s.month.isoformat()[:7], s.pay_date, s.net_pay_minor) for s in repository.payslips()
    ]
    return project(
        start[0],
        start[1],
        today or date.today(),
        pays,
        repository.fixed_costs(),
        card_spending_by_month(repository),
        repository.planned_flows(),
        loan=loan,
    )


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


def monthly_outflows(repository: Repository) -> int | None:
    """One month of outflows, as the Cash projection's reserve: the next 12 months' fixed
    costs, tax, card bills and loan-account top-ups, over 12; None without a projection."""
    account_id = projection_account(repository)
    projection = cash_projection(repository, account_id) if account_id else None
    return projection.reserve_minor if projection else None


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
        ratios=ratios(latest, buckets, monthly_outflows(repository)),
    )


# --- Employer-share risk (docs/employer_risk.md) --------------------------------------------

JOB_LOSS_KEY = "employer_risk.job_loss"  # JSON: {"rate": 0.7, "months": 18}
BUY_COST_KEY = "employer_risk.buy_cost"  # buying the ETF, a share of the amount, e.g. 0.003
UBS_SERIES, WORLD_SERIES, FX_SERIES, ETF_SERIES = (
    "UBSG total return",
    "MSCI World (USD)",
    "USD/CHF",
    "URTH total return",
)


@dataclass(frozen=True)
class Release:
    day: date
    shares: int  # purchased shares released
    matches_net_minor: int
    value_minor: int  # both at today's price (the matches after withholding)


@dataclass(frozen=True)
class EmployerRisk:
    price: Decimal
    price_date: date | None
    owned_minor: int  # the shares held, at the latest price
    owned_shares: int
    unvested_net_minor: int
    purchases_minor: int  # the next 12 months, from the payslips
    bonus_minor: int  # net, as last year
    gross_monthly_minor: int
    net_worth_minor: int
    job: JobLoss
    cases: list[StressCase]
    unemployment_pay_minor: int
    outflows_minor: int | None  # one month, as the Cash projection's reserve
    case_frequency: dict[str, float | None]  # case -> share of 12-month windows that bad
    odds: list[LossOdds]
    history: tuple[str, str] | None  # first and last month of the share's series
    fetched_on: str | None
    release: Release | None
    switch: SwitchStats | None
    dividend: float | None  # the world index's dividends, a year
    sale_cost: float | None  # fees / proceeds of the recorded sales
    buy_cost: float | None


def job_loss(repository: Repository) -> JobLoss:
    stored = repository.get_setting(JOB_LOSS_KEY)
    if not stored:
        return JobLoss()
    values = json.loads(stored)
    return JobLoss(rate=float(values["rate"]), months=int(values["months"]))


def employer_risk(repository: Repository) -> EmployerRisk | None:
    """None without a share price or plan data."""
    summary = equity_summary(repository)
    if summary.price is None or summary.exposure is None:
        return None
    recent = repository.payslips()[-12:]
    pays = [Pay(p.month.isoformat()[:7], p.pay_date, p.net_pay_minor) for p in recent]
    bonus = find_bonus(pays)
    gross = round(statistics.median(p.gross_minor for p in recent)) if recent else 0
    purchases = round(statistics.median(p.equity_minor for p in recent)) * 12 if recent else 0
    job = job_loss(repository)
    owned = summary.plan_value_minor or 0
    unvested = summary.exposure.unvested_net_minor
    bonus_minor = bonus.extra_minor if bonus else 0
    cases = stress_cases(owned, unvested, bonus_minor, gross, job)

    ubs = repository.market_history(UBS_SERIES)
    world_usd = repository.market_history(WORLD_SERIES)
    fx = repository.market_history(FX_SERIES)
    etf = repository.market_history(ETF_SERIES)
    info = repository.market_history_info().get(UBS_SERIES)
    dividend = dividend_yield(etf, world_usd) if etf and world_usd else None
    switch = None
    if ubs and world_usd and fx and dividend is not None:
        switch = switch_stats(ubs, world_in_chf(world_usd, fx, dividend))

    release = None
    if summary.calendar:
        first = summary.calendar[0]
        shares_value = round_to_minor(summary.price * first.restricted_shares)[0]
        release = Release(
            first.vest_date,
            first.restricted_shares,
            first.net_minor,
            shares_value + first.net_minor,
        )
    sales = repository.equity_sales()
    proceeds = sum(s.proceeds_minor for s in sales)
    stored_cost = repository.get_setting(BUY_COST_KEY)
    return EmployerRisk(
        price=summary.price,
        price_date=summary.price_date,
        owned_minor=owned,
        owned_shares=summary.outstanding_shares,
        unvested_net_minor=unvested,
        purchases_minor=purchases,
        bonus_minor=bonus_minor,
        gross_monthly_minor=gross,
        net_worth_minor=summary.exposure.net_worth_minor,
        job=job,
        cases=cases,
        unemployment_pay_minor=unemployment_pay(gross, job),
        outflows_minor=monthly_outflows(repository),
        case_frequency={c.name: frequency_below(ubs, c.fall) if ubs else None for c in cases},
        odds=loss_odds(ubs) if ubs else [],
        history=(info[0], info[1]) if info else None,
        fetched_on=info[2] if info else None,
        release=release,
        switch=switch,
        dividend=dividend,
        sale_cost=sum(s.fees_minor for s in sales) / proceeds if proceeds else None,
        buy_cost=float(stored_cost) if stored_cost else None,
    )


# --- Forecast (ROADMAP Phase 5, docs/forecast.md) ----------------------------------------------


def _median(values: list[int]) -> int:
    return round(statistics.median(values)) if values else 0


EMPLOYER_PENSION_KEY = "forecast.employer_pension_minor"  # CHF centimes a month


def employer_pension_minor(repository: Repository) -> int:
    """The employer's monthly pillar 2 contribution, from the pension fund's certificate
    (not on the payslip); 0 when not set."""
    stored = repository.get_setting(EMPLOYER_PENSION_KEY)
    return int(stored) if stored else 0


def forecast_inputs(repository: Repository, today: date | None = None) -> ForecastInputs | None:
    """What the forecast starts from: the latest balance sheet, the payslips, the fixed costs,
    the card spending, the SCPI loan and the matching shares still to vest. None without a
    balance sheet."""
    latest = latest_balances(repository)
    if not latest:
        return None
    start = max(day for _, day in latest.values())
    valuations = repository.account_valuations()
    accounts: list[AccountState] = []
    for account in repository.list_accounts(include_archived=False):
        if account.id not in latest:
            continue
        method, rate = valuations.get(
            account.id, (default_method(account.account_type, account.name), None)
        )
        accounts.append(
            AccountState(
                account.id,
                account.name,
                account.side == AccountSide.ASSET,
                method,
                rate,
                latest[account.id][0],
            )
        )
    known = {a.id for a in accounts}

    slips = sorted(repository.payslips(), key=lambda s: s.month)
    recent = slips[-12:]
    pays = [Pay(s.month.isoformat()[:7], s.pay_date, s.net_pay_minor) for s in recent]
    bonus = find_bonus(pays)
    salary = 0
    if recent:
        last = recent[-1]
        is_bonus = bonus is not None and last.month.month == bonus.month_number
        salary = bonus.usual_minor if bonus and is_bonus else last.net_pay_minor
    pension_account = next((a.id for a in accounts if a.method == "pension_2"), None)
    equity_account = repository.equity_account_id()

    card = card_spending_by_month(repository)
    running = (today or date.today()).isoformat()[:7]  # the 3 complete months before it
    card_minor = card_average(card, running) if card else 0

    loan_account: str | None = None
    loan_months: dict[str, tuple[int, int, int]] = {}
    for loan in repository.loans():
        quote = repository.fx_rate(loan.currency)
        if quote is None or loan.account_id not in known:
            continue
        loan_account = loan.account_id
        for row in schedule(loan.terms):
            if row.due_date <= start:
                continue
            paid_interest = Decimal(0) if row.deferred else row.interest + row.insurance
            loan_months[row.due_date.isoformat()[:7]] = (
                round_to_minor(paid_interest * quote[0])[0],
                round_to_minor(row.principal * quote[0])[0],
                round_to_minor(row.closing * quote[0])[0],
            )
        break

    year_before = add_months(start, -12)
    scpi = sum(
        r.chf_minor for r in repository.income_receipts() if year_before < r.receipt_date <= start
    )
    vesting: list[tuple[date, int]] = []
    equity = equity_summary(repository, start)
    for event in equity.calendar:
        if event.vest_date > start and event.net_minor:
            vesting.append((event.vest_date, event.net_minor))

    return ForecastInputs(
        start=start,
        accounts=accounts,
        cash_account_id=projection_account(repository),
        salary_minor=salary,
        bonus=(bonus.month_number, bonus.extra_minor) if bonus else None,
        pension_minor=_median([s.pension_minor for s in recent]),
        employer_pension_minor=employer_pension_minor(repository),
        pension_account_id=pension_account,
        equity_minor=_median([s.equity_minor for s in recent]),
        equity_account_id=equity_account if equity_account in known else None,
        fixed_costs=repository.fixed_costs(),
        card_minor=card_minor,
        loan_account_id=loan_account,
        loan_months=loan_months,
        scpi_monthly_minor=round(scpi / 12),
        vesting=vesting,
        planned=[
            (f.flow_date, f.signed_minor) for f in repository.planned_flows() if f.flow_date > start
        ],
    )


def forecast_scenarios(
    repository: Repository, inputs: ForecastInputs | None = None
) -> list[ForecastResult]:
    """Pessimistic, baseline and optimistic from the stored assumptions, then the saved
    scenarios."""
    inputs = inputs or forecast_inputs(repository)
    if inputs is None:
        return []
    base = repository.forecast_assumptions()
    results = [forecast(inputs, scenario(base, n), n) for n in (PESSIMISTIC, BASELINE, OPTIMISTIC)]
    results += [forecast(inputs, a, name) for _, name, a in repository.saved_scenarios()]
    return results


def record_forecast_run(
    repository: Repository, today: date | None = None, only_existing: bool = False
) -> date | None:
    """Store the baseline forecast from the latest balance sheet (docs/goals.md). Call after
    a change to the balance sheet: only the latest one has its run (re)made, so the runs of
    earlier balance sheets stay as they were made. ``only_existing``: remake the latest
    balance sheet's run if it has one, never start a new one (a single balance edited between
    monthly updates). Returns the date of the run written, else None."""
    inputs = forecast_inputs(repository, today)
    if inputs is None:
        return None
    snapshots = repository.list_snapshots()
    if snapshots and snapshots[-1].snapshot_date > inputs.start:
        return None  # a later balance sheet without entries: nothing to start from
    if only_existing and inputs.start not in {r.snapshot_date for r in repository.forecast_runs()}:
        return None
    base = scenario(repository.forecast_assumptions(), BASELINE)
    repository.save_forecast_run(make_run(inputs, base, today or date.today()))
    return inputs.start


@dataclass(frozen=True)
class GoalView:
    status: GoalStatus
    reached_now: bool
    target_month: dict[str, str | None]  # scenario name -> first month reached
    stretch_month: dict[str, str | None]


def _snapshot_values(repository: Repository) -> list[tuple[date, dict[str, int], int]]:
    """Per snapshot: (date, balances as stored, net worth)."""
    found: dict[date, tuple[dict[str, int], list[int]]] = {}
    for row in repository.entry_rows():
        balances, total = found.setdefault(row.snapshot_date, ({}, [0]))
        balances[row.account_id] = row.amount_minor
        total[0] += row.amount_minor if row.side == AccountSide.ASSET else -row.amount_minor
    return [(day, b, t[0]) for day, (b, t) in sorted(found.items())]


def goal_views(repository: Repository, results: Iterable[ForecastResult]) -> list[GoalView]:
    snapshots = _snapshot_values(repository)
    if not snapshots:
        return []
    results = list(results)
    latest_day, latest_balances_, latest_nw = snapshots[-1]
    views: list[GoalView] = []
    for goal in repository.goals():
        baseline = 0
        if goal.metric in NEEDS_START and goal.period_start is not None:
            before = [s for s in snapshots if s[0] <= goal.period_start] or snapshots[:1]
            _, balances, nw = before[-1]
            baseline = (
                nw
                if goal.metric == "net_worth_increase"
                else balances.get(goal.account_id or "", 0)
            )
        current = value_of(goal, latest_balances_, latest_nw, baseline)
        status = GoalStatus(goal, current, baseline, latest_day)
        views.append(
            GoalView(
                status,
                goal.reached(current),
                {r.name: projected_month(goal, r, baseline) for r in results},
                {r.name: projected_month(goal, r, baseline, goal.stretch_minor) for r in results}
                if goal.stretch_minor is not None
                else {},
            )
        )
    return views
