"""Investment portfolios and the employer equity plan."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from ..data.equity_import import INSTRUMENT_ID
from ..data.portfolio_store import WITHHOLDING_KEY
from ..data.repository import Repository
from ..engine.equity import (
    DEFAULT_WITHHOLDING,
    CycleResult,
    Exposure,
    VestingEvent,
    analyse_cycles,
    exposure,
    measured_withholding,
    vesting_calendar,
)
from ..engine.portfolio import AccountPortfolio, PositionRow, portfolios
from ..models.account import AccountSide
from ..models.equity_plan import EquityPlanSale
from ..models.money import round_to_minor
from .balances import latest_balances, snapshot_values

LIQUID_TYPES = frozenset(
    {"cash", "savings", "investment", "brokerage", "employee_equity", "credit_card"}
)


def account_portfolios(repository: Repository) -> list[AccountPortfolio]:
    return portfolios(repository.list_positions(), latest_balances(repository))


@dataclass(frozen=True)
class FundHolding:
    account_id: str
    account: str
    units: Decimal
    value_minor: int
    gain_minor: int


@dataclass(frozen=True)
class FundLine:
    """One fund across the accounts that hold it."""

    instrument_id: str
    name: str
    asset_class: str
    expense_ratio: Decimal | None
    ytd: Decimal | None  # the price's change since the last price of last year (CHF)
    holdings: list[FundHolding]  # largest first
    price_date: date | None = None  # the latest price's day (value, gain and YTD use it)

    @property
    def value_minor(self) -> int:
        return sum(h.value_minor for h in self.holdings)

    @property
    def gain_minor(self) -> int:
        return sum(h.gain_minor for h in self.holdings)

    @property
    def yearly_cost_minor(self) -> int | None:
        if self.expense_ratio is None:
            return None
        return int((self.expense_ratio * self.value_minor).to_integral_value())


def fund_lines(
    positions: list[PositionRow], names: dict[str, str], year_start: dict[str, Decimal]
) -> list[FundLine]:
    """The priced positions held, grouped by fund, largest fund first."""
    grouped: dict[str, list[PositionRow]] = {}
    for p in positions:
        if p.quantity and p.price is not None:
            grouped.setdefault(p.instrument_id, []).append(p)
    lines = []
    for instrument_id, held in grouped.items():
        first = held[0]
        base = year_start.get(instrument_id)
        ytd = None
        if base and first.price is not None and first.price_date is not None:
            ytd = first.price / base - 1
        lines.append(
            FundLine(
                instrument_id,
                first.name,
                first.asset_class,
                first.expense_ratio,
                ytd,
                sorted(
                    (
                        FundHolding(
                            p.account_id,
                            names.get(p.account_id, "?"),
                            p.quantity,
                            p.value_minor,
                            p.gain_minor,
                        )
                        for p in held
                    ),
                    key=lambda h: -h.value_minor,
                ),
                first.price_date,
            )
        )
    return sorted(lines, key=lambda f: (-f.value_minor, f.instrument_id))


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
        # The latest balance sheet only: a closed account's last balance is not owned any more.
        snapshots = snapshot_values(repository)
        balances, net_worth = snapshots[-1][1:] if snapshots else ({}, 0)
        accounts = {a.id: a for a in repository.list_accounts()}
        liquid = 0
        for account_id_, amount in balances.items():
            account = accounts[account_id_]
            if account.account_type in LIQUID_TYPES:
                liquid += amount if account.side == AccountSide.ASSET else -amount
        owned = balances.get(account_id, 0) if account_id else 0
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
