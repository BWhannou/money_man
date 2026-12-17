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
from ..engine.portfolio import AccountPortfolio, portfolios
from ..models.account import AccountSide
from ..models.equity_plan import EquityPlanSale
from ..models.money import round_to_minor
from .balances import latest_balances

LIQUID_TYPES = frozenset(
    {"cash", "savings", "investment", "brokerage", "employee_equity", "credit_card"}
)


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
