"""Operations that combine storage and calculations, shared by the app and the CLI."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from .data.equity_import import INSTRUMENT_ID
from .data.portfolio_store import WITHHOLDING_KEY
from .data.repository import Repository, StoredFlow
from .engine.budget import MonthSummary, TransferMove, monthly_summary
from .engine.cash_flow import FlowEstimate, attach_exact_flows, estimate_flows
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
from .engine.portfolio import AccountPortfolio, portfolios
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
