"""The cash flow statement (docs/cash_flow.md)."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from ..data.equity_import import INSTRUMENT_ID
from ..data.portfolio_store import WITHHOLDING_KEY
from ..data.repository import Repository
from ..data.ubs_transactions_import import MONEY_IN, MONEY_OUT
from ..engine.cash_flow_statement import (
    SAVING_ACCOUNT_TYPES,
    PeriodInputs,
    Statement,
    add,
    statement,
)
from ..engine.cash_projection import (
    add_months,
)
from ..engine.equity import (
    DEFAULT_WITHHOLDING,
    AwardKind,
    AwardStatus,
    measured_withholding,
)
from ..engine.fixed_costs import SAVING, SPENDING, TAX
from ..engine.forecast import (
    default_method,
)
from ..engine.loan import schedule
from ..models.money import round_to_minor
from ..models.month import Month
from ..services.share_simulation import PRICE_SERIES
from .balances import snapshot_values
from .flows import month_summary
from .investments import equity_summary
from .trips import missing_for, trip_periods


def _by_name(pairs: Iterable[tuple[str, int]]) -> tuple[tuple[str, int], ...]:
    totals: dict[str, int] = {}
    for name, amount in pairs:
        totals[name] = totals.get(name, 0) + amount
    return tuple(totals.items())


LIST_LAG = timedelta(days=5)  # a trade appears in the bank's transaction list once booked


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
    """Each vesting day and the value of the shares delivered then (the rest of the vest is
    paid in cash, inside the gross pay), at the latest price on or before that day."""
    _, awards = repository.equity_plan()
    delivered: dict[date, Decimal] = {}
    for award in awards:
        if award.kind == AwardKind.DELIVERY and award.status == AwardStatus.VESTED:
            delivered[award.vest_date] = delivered.get(award.vest_date, Decimal(0)) + award.quantity
    if not delivered:
        return []
    prices = share_prices(repository)
    found = []
    for day, quantity in sorted(delivered.items()):
        price = _price_on(prices, day)
        if price is not None:
            found.append((day, round_to_minor(quantity * price)[0]))
    return found


def share_prices(repository: Repository) -> list[tuple[date, Decimal]]:
    """The employer share's daily prices, with the monthly closes (market_history, dated
    on the month's last day) where there is no daily price: the daily ones start late."""
    found: dict[date, Decimal] = {}
    for month, value in repository.market_history(PRICE_SERIES).items():
        found[Month.parse(month).last_day] = Decimal(str(value))
    for day, price in repository.price_history([INSTRUMENT_ID])[INSTRUMENT_ID]:
        found[day] = price
    return sorted(found.items())


def _price_on(prices: list[tuple[date, Decimal]], day: date) -> Decimal | None:
    """The latest price on or before ``day``; else the first one."""
    before = [price for price_day, price in prices if price_day <= day]
    return before[-1] if before else (prices[0][1] if prices else None)


@dataclass(frozen=True)
class Granted:
    quantity: Decimal  # notional shares: matches and dividend equivalents
    net_minor: int  # after the assumed tax withheld in shares, at the grant-day price
    vest_dates: tuple[date, ...]


def granted_shares(repository: Repository, months: Iterable[Month]) -> Granted:
    """Matching shares and dividend equivalents granted in ``months``: contingent
    income, valued at the price on or before each grant day, after the assumed withholding."""
    wanted = set(months)
    _, awards = repository.equity_plan()
    stored = repository.get_setting(WITHHOLDING_KEY)
    withholding = (
        Decimal(stored) if stored else (measured_withholding(awards) or DEFAULT_WITHHOLDING)
    )
    prices = share_prices(repository)
    quantity, value, vests = Decimal(0), Decimal(0), set()
    for award in awards:
        if award.kind == AwardKind.DELIVERY or Month.of(award.grant_date) not in wanted:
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


def month_inputs(repository: Repository, month: Month) -> PeriodInputs:
    """Everything the cash flow statement needs for one month."""
    saving_ids = saving_accounts(repository)
    slips = [s for s in repository.payslips() if s.month in month]
    scpi = sum(r.chf_minor for r in repository.income_receipts() if r.receipt_date in month)
    summary = month_summary(repository, str(month))
    spending = tuple(
        (line.name, line.actual_minor) for line in summary.lines if line.kind == "expense"
    )
    interest = principal = 0
    for loan in repository.loans():
        quote = repository.fx_rate(loan.currency)
        if quote is None:
            continue
        for row in schedule(loan.terms):
            if row.due_date not in month or row.deferred:
                continue
            interest += round_to_minor((row.interest + row.insurance) * quote[0])[0]
            principal += round_to_minor(row.principal * quote[0])[0]
    # Where the bank's transaction list covers a day, its money in and out is what was
    # invested; elsewhere, the trades recorded in the app. A sale of the equity plan's
    # shares is stored as a sale, not a trade: it counts as one, for what it paid (the
    # shares came in as contributions and vesting).
    periods = repository.flow_periods()

    flows = repository.account_flows()
    known = {(f.account_id, f.trade_date) for f in flows if f.kind in (MONEY_IN, MONEY_OUT)}

    def listed(account_id: str, day: date) -> bool:
        """The list has the day's trades. In its last days a trade recorded in the app may
        not be in it yet: it is, if the list has a trade of that day."""
        ends = [p.end for p in periods if p.account_id == account_id and p.start <= day <= p.end]
        return bool(ends) and (day <= max(ends) - LIST_LAG or (account_id, day) in known)

    buys = (
        sum(
            t.cash_minor
            for t in repository.list_trades()
            if t.trade_date in month
            and t.account_id not in saving_ids
            and not listed(t.account_id, t.trade_date)
        )
        + sum(
            f.amount_minor
            for f in flows
            if f.flow_date in month
            and f.kind in (MONEY_IN, MONEY_OUT)
            and f.account_id not in saving_ids
        )
        - sum(s.net_minor for s in repository.equity_sales() if s.sale_date in month)
    )
    # Unlisted shares have no bank list and no trades: the transfers recorded say what went in.
    unlisted = {a.id for a in repository.list_accounts() if a.account_type == "private_equity"}
    for t in repository.list_transfers():
        if t.transfer_date in month:
            into, out_of = t.to_account_id in unlisted, t.from_account_id in unlisted
            buys += (into - out_of) * t.amount_minor
    trips = sum(p.trips_minor for p in trip_periods(repository, month))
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
        vested_minor=sum(v for day, v in vested_shares(repository) if day in month),
        loan_interest_insurance_minor=interest,
        loan_principal_minor=principal,
        net_buys_minor=buys,
        trips_minor=trips,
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
    month: Month
    month_inputs: PeriodInputs
    year_inputs: PeriodInputs  # January to ``year_to``
    year_months: int
    year_to: Month  # the year column's last month: ``month``, or the last with a payslip
    unvested: Unvested | None = None  # at the month's end: contingent, not counted
    granted_month: Granted | None = None  # matching shares granted: contingent, not counted
    granted_year: Granted | None = None
    month_check: SavingCheck | None = None  # the statement's saving against the balance sheets
    year_check: SavingCheck | None = None
    trips_missing: tuple[tuple[Month, str], ...] = ()  # a warning per month: see missing_for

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
    repository: Repository, months: list[Month], saving_minor: int, whole_start: bool = False
) -> SavingCheck | None:
    """Check ``saving_minor``, the statement's saving over ``months`` (consecutive),
    against the balance sheets: the latest one of the last month, and the latest one before
    the first month (``whole_start``: any; else it must be in the month before). None when
    either is missing."""
    saving_ids = saving_accounts(repository)
    cards = {a.id for a in repository.list_accounts() if a.account_type == "credit_card"}
    first = months[0].first_day
    before = add_months(first, -1)
    starts = [s for s in snapshot_values(repository) if s[0] < first]
    ends = [s for s in snapshot_values(repository) if s[0] in months[-1]]
    if not starts or not ends or (not whole_start and starts[-1][0] < before):
        return None

    def kept(balances: dict[str, int]) -> int:
        return sum(v for k, v in balances.items() if k in saving_ids) - sum(
            v for k, v in balances.items() if k in cards
        )

    start, end = starts[-1], ends[-1]
    return SavingCheck(start[0], end[0], kept(end[1]) - kept(start[1]), saving_minor)


def cash_flow_view(repository: Repository, month: Month) -> CashFlowView:
    months = list(Month(month.year, 1).until(month))
    inputs = [month_inputs(repository, m) for m in months]
    # The year column stops at the last month with a payslip: a month whose payslip is not
    # in yet has its costs without its income.
    k = len(months)
    if any(i.payslip_count for i in inputs):
        while k > 1 and inputs[k - 1].payslip_count == 0:
            k -= 1
    year_inputs = add(inputs[:k])
    unvested = unvested_shares(repository, month.last_day)
    month_saving = statement(inputs[-1]).saving_minor
    return CashFlowView(
        month,
        inputs[-1],
        year_inputs,
        k,
        months[k - 1],
        unvested,
        granted_shares(repository, [month]),
        granted_shares(repository, months[:k]),
        saving_check(repository, [month], month_saving) if inputs[-1].payslip_count else None,
        saving_check(repository, months[:k], statement(year_inputs).saving_minor, whole_start=True),
        tuple((m, why) for m in months if (why := missing_for(repository, m))),
    )


def cash_flow_months(repository: Repository) -> list[Month]:
    """Months with transactions, a payslip or an income receipt, the latest first."""
    months = {Month.parse(m) for m in repository.transaction_months()}
    months |= {Month.of(s.month) for s in repository.payslips()}
    months |= {Month.of(r.receipt_date) for r in repository.income_receipts()}
    return sorted(months, reverse=True)


def new_money(repository: Repository) -> Callable[[list[Month]], int | None]:
    """For the year-on-year split: what the statement kept over some months (saving +
    investment = after-tax income - spending); None when a month has no payslip, since its
    income would be missing. Each month's inputs are read once."""
    paid = {Month.of(s.month) for s in repository.payslips()}
    inputs: dict[Month, PeriodInputs] = {}

    def kept(months: list[Month]) -> int | None:
        if not months or any(m not in paid for m in months):
            return None
        for m in months:
            if m not in inputs:
                inputs[m] = month_inputs(repository, m)
        total = statement(add([inputs[m] for m in months]))
        return total.saving_minor + total.investment_minor

    return kept


EMPLOYER_PENSION_KEY = "forecast.employer_pension_minor"  # CHF centimes a month


def employer_pension_minor(repository: Repository) -> int:
    """The employer's monthly pillar 2 contribution, from the pension fund's certificate
    (not on the payslip); 0 when not set."""
    stored = repository.get_setting(EMPLOYER_PENSION_KEY)
    return int(stored) if stored else 0
