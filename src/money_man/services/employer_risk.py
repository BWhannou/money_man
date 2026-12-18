"""Employer-share risk (docs/employer_risk.md)."""

import json
import statistics
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from ..data.repository import Repository
from ..engine.cash_projection import (
    Pay,
    find_bonus,
)
from ..engine.employer_risk import (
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
from ..models.money import round_to_minor
from ..models.month import month_text
from .cash_projection import monthly_outflows
from .investments import equity_summary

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
    pays = [Pay(month_text(p.month), p.pay_date, p.net_pay_minor) for p in recent]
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
