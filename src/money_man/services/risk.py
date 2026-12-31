"""The Finance screen's Risk section, gathered from the latest balance sheet, the employer
risk and the Cash projection (docs/finance.md)."""

import json
from dataclasses import dataclass
from datetime import date

from ..data.repository import Repository
from ..engine.employer_risk import dividend_yield, world_in_chf
from ..engine.risk import Cover, CurrencyLine, RiskCase, cover, risk_cases, worst_window
from ..models.account import AccountSide
from .cash_flow import pension_account_id
from .cash_projection import LOAN_ACCOUNT_KEY, monthly_outflows
from .employer_risk import ETF_SERIES, FX_SERIES, WORLD_SERIES, employer_risk

LIMITS_KEY = "risk.limits"  # JSON {"employer_share": 0.1, "months": 6}, each optional
EURO_KEY = "risk.euro_accounts"  # JSON list of the accounts held in euros
CASH_TYPES = ("cash", "savings")
# Accounts the user can tick as euros. Not the investments: their funds have a listing currency.
EURO_TYPES = (*CASH_TYPES, "private_equity", "other")


@dataclass(frozen=True)
class Limits:
    """The user's own; None: not set, so no action."""

    employer_share: float | None = None  # of net worth, at most
    months: float | None = None  # of outflows covered by cash, at least


@dataclass(frozen=True)
class RiskView:
    day: date
    net_worth_minor: int
    employer_minor: int
    cash_minor: int  # cash and savings less the credit cards
    outflows_minor: int | None  # a month
    cases: tuple[RiskCase, ...]
    euro: tuple[CurrencyLine, ...]
    foreign: CurrencyLine | None  # funds listed in another currency, not hedged
    covers: tuple[Cover, ...]
    unemployment_minor: int | None  # a month, before tax
    property_minor: int
    loans_minor: int
    limits: Limits

    @property
    def employer_share(self) -> float | None:
        return self.employer_minor / self.net_worth_minor if self.net_worth_minor > 0 else None

    @property
    def cash_months(self) -> float | None:
        return self.covers[0].months

    @property
    def euro_net(self) -> CurrencyLine:
        return CurrencyLine("Net", sum(x.amount_minor for x in self.euro))

    @property
    def over_share_minor(self) -> int:
        """Employer shares above the user's limit."""
        limit = self.limits.employer_share
        if limit is None or self.net_worth_minor <= 0:
            return 0
        return max(0, self.employer_minor - round(limit * self.net_worth_minor))

    @property
    def short_cash_minor(self) -> int:
        """Cash missing to reach the user's minimum of months."""
        if self.limits.months is None or not self.outflows_minor:
            return 0
        return max(0, round(self.limits.months * self.outflows_minor) - self.cash_minor)


def risk_limits(repository: Repository) -> Limits:
    stored = json.loads(repository.get_setting(LIMITS_KEY) or "{}")
    return Limits(stored.get("employer_share"), stored.get("months"))


def euro_accounts(repository: Repository) -> set[str]:
    """The accounts held in euros (``EURO_TYPES``): as chosen, else the one paying a euro loan."""
    stored = repository.get_setting(EURO_KEY)
    if stored is not None:
        return set(json.loads(stored))
    paying = repository.get_setting(LOAN_ACCOUNT_KEY)
    has_loan = any(loan.currency == "EUR" for loan in repository.loans())
    return {paying} if paying and has_loan else set()


def save_risk_settings(repository: Repository, limits: Limits, euro: set[str]) -> None:
    values = {"employer_share": limits.employer_share, "months": limits.months}
    kept = {k: v for k, v in values.items() if v is not None}
    repository.set_setting(LIMITS_KEY, json.dumps(kept) if kept else None)
    repository.set_setting(EURO_KEY, json.dumps(sorted(euro)))


def risk_view(repository: Repository) -> RiskView | None:
    rows = repository.entry_rows()
    if not rows:
        return None
    day = max(r.snapshot_date for r in rows)
    latest = [r for r in rows if r.snapshot_date == day and r.amount_minor]
    assets = [r for r in latest if r.side != AccountSide.LIABILITY]
    debts = [r for r in latest if r.side == AccountSide.LIABILITY]

    def owned(*types: str) -> int:
        return sum(r.amount_minor for r in assets if r.account_type in types)

    def owed(*types: str) -> int:
        return sum(r.amount_minor for r in debts if r.account_type in types)

    pension = pension_account_id(repository)
    invested = owned("investment", "brokerage")
    stocks = invested + sum(
        r.amount_minor for r in assets if r.account_type == "retirement" and r.account_id != pension
    )
    world, fx, etf = (repository.market_history(s) for s in (WORLD_SERIES, FX_SERIES, ETF_SERIES))
    dividend = dividend_yield(etf, world) if etf and world else None
    worst = worst_window(world_in_chf(world, fx, dividend)) if fx and dividend is not None else None
    employer = employer_risk(repository)
    cases = risk_cases(employer.cases, stocks, worst) if employer else []

    euros = euro_accounts(repository) | {
        h.account_id for h in repository.real_estate_holdings() if h.currency == "EUR"
    }
    euro_loans = {loan.account_id for loan in repository.loans() if loan.currency == "EUR"}
    euro = [CurrencyLine(r.account_name, r.amount_minor) for r in assets if r.account_id in euros]
    euro += [
        CurrencyLine(r.account_name, -r.amount_minor) for r in debts if r.account_id in euro_loans
    ]
    listed = repository.listing_currencies()
    foreign = sum(
        p.value_minor
        for p in repository.list_positions()
        if listed.get(p.instrument_id, "CHF") != "CHF"
    )

    outflows = monthly_outflows(repository)
    cash = owned(*CASH_TYPES) - owed("credit_card")
    covers = [
        cover("Cash and savings, less the cards", cash, outflows),
        cover("+ investments sellable within days", cash + invested, outflows),
    ]
    if worst is not None and worst[1] < 0:
        after = cash + round(invested * (1 + worst[1]))
        covers.append(cover(f"Same, after {worst[0][:4]} everywhere", after, outflows))
    return RiskView(
        day,
        sum(r.amount_minor for r in assets) - sum(r.amount_minor for r in debts),
        owned("employee_equity"),
        cash,
        outflows,
        tuple(cases),
        tuple(euro),
        CurrencyLine("Funds in foreign currencies, not hedged", foreign) if foreign else None,
        tuple(covers),
        employer.unemployment_pay_minor if employer else None,
        owned("real_estate"),
        owed("loan", "mortgage"),
        risk_limits(repository),
    )
