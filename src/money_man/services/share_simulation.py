"""Inputs of the UBS share price simulation (engine/share_simulation.py) from the database."""

import math
from dataclasses import dataclass
from datetime import date
from statistics import correlation, stdev

from ..data.option_prices import SETTING_KEY as OPTIONS_KEY
from ..data.option_prices import Chain, chains_from_json
from ..data.repository import Repository
from ..engine.share_simulation import (
    CycleRisk,
    MarketRisk,
    chf_volatility,
    cycle_risk,
    dividend_yield,
    market_risk,
    yearly_volatility,
)
from .employer_risk import FX_SERIES, UBS_SERIES
from .investments import EquitySummary

PRICE_SERIES = "UBSG price"  # data/market_prices.RISK_SERIES: the price without dividends
RATE_KEY = "share_simulation.risk_free"  # the CHF risk-free rate, e.g. "0.005"
DEFAULT_RATE = 0.005
WINDOWS = (("5y", "last 5 years", 60), ("10y", "last 10 years", 120), ("all", "whole history", 0))


@dataclass(frozen=True)
class Measure:
    key: str
    label: str
    months: int  # monthly returns measured
    since: str  # first month
    volatility: float
    past_return: float  # yearly expected return the period shows: log mean + sigma^2 / 2


def measures(repository: Repository) -> list[Measure]:
    """Volatility and past return of the UBS share (dividends reinvested) over a few windows."""
    history = repository.market_history(UBS_SERIES)
    months = sorted(history)
    found = []
    for key, label, count in WINDOWS:
        chosen = months[-(count + 1) :] if count else months
        prices = [history[m] for m in chosen]
        sigma = yearly_volatility(prices)
        if sigma is None or (count and len(chosen) < count + 1):
            continue
        returns = len(prices) - 1
        log_mean = math.log(prices[-1] / prices[0]) / returns * 12
        found.append(Measure(key, label, returns, chosen[0], sigma, log_mean + sigma * sigma / 2))
    return found


def ubs_prices(repository: Repository) -> list[float]:
    """The monthly UBS share prices, dividends reinvested, oldest first."""
    history = repository.market_history(UBS_SERIES)
    return [history[m] for m in sorted(history)]


def window_months(key: str) -> int:
    return next(count for k, _, count in WINDOWS if k == key)


@dataclass(frozen=True)
class Dividend:
    rate: float  # yearly yield
    since: str  # the 12 months measured: since -> until
    until: str


def measured_dividend(repository: Repository) -> Dividend | None:
    """The UBS dividend yield over the last 12 months: total-return growth minus price growth.
    None until the price series is fetched (Update the price history, UBS risk section)."""
    total = repository.market_history(UBS_SERIES)
    price = repository.market_history(PRICE_SERIES)
    months = sorted(set(total) & set(price))
    if len(months) < 13:
        return None
    since, until = months[-13], months[-1]
    rate = dividend_yield([total[since], total[until]], [price[since], price[until]])
    return None if rate is None else Dividend(max(rate, 0.0), since, until)


def risk_free(repository: Repository) -> float:
    stored = repository.get_setting(RATE_KEY)
    return float(stored) if stored else DEFAULT_RATE


def cycle_risks(
    summary: EquitySummary, mu: float, sigma: float, rate: float, q: float = 0.0
) -> list[CycleRisk]:
    """The break-even, the chance of a loss and the put of each cycle not vested yet."""
    if summary.price is None or summary.price_date is None:
        return []
    today: date = summary.price_date
    found = []
    for cycle in summary.cycles:
        if cycle.vested or not cycle.bought or cycle.vest_date <= today:
            continue
        risk = cycle_risk(
            cycle.plan_year,
            (cycle.vest_date - today).days / 365.25,
            cycle.cost_minor / 100,
            cycle.bought,
            float(cycle.unvested_notional),
            float(summary.withholding),
            float(summary.price),
            mu,
            sigma,
            rate,
            q,
        )
        if risk is not None:
            found.append(risk)
    return found


@dataclass(frozen=True)
class MarketView:
    chains: list[Chain]
    fetched_on: date
    risks: list[MarketRisk]


def fx_measures(repository: Repository, months: int = 60) -> tuple[float, float] | None:
    """The yearly volatility of the CHF in USD and its correlation with the UBS share in
    CHF, on the last ``months`` monthly returns: converts a USD volatility to CHF."""
    ubs = repository.market_history(UBS_SERIES)
    fx = repository.market_history(FX_SERIES)  # CHF per USD
    common = sorted(set(ubs) & set(fx))[-(months + 1) :]
    if len(common) < 13:
        return None
    share = [math.log(ubs[b] / ubs[a]) for a, b in zip(common, common[1:], strict=False)]
    chf = [-math.log(fx[b] / fx[a]) for a, b in zip(common, common[1:], strict=False)]
    return stdev(chf) * math.sqrt(12), correlation(share, chf)


def market_view(
    repository: Repository,
    summary: EquitySummary,
    risks: list[CycleRisk],
    rate: float,
    dividend: float,
) -> MarketView | None:
    """Each cycle valued at the listed options last fetched (Eurex, else Yahoo)."""
    chains, fetched_on = chains_from_json(repository.get_setting(OPTIONS_KEY))
    if not chains or fetched_on is None or summary.price is None:
        return None
    price = float(summary.price)
    vesting = {c.plan_year: c.vest_date for c in summary.cycles}
    fx = fx_measures(repository)
    found = []
    for risk in risks:
        chain = next(
            (
                c
                for c in sorted(chains, key=lambda c: c.expiry)
                if c.expiry >= vesting[risk.plan_year]
            ),
            max(chains, key=lambda c: c.expiry),
        )
        rows = [(r.strike, r.call, r.put) for r in chain.rows]
        years = (chain.expiry - chain.as_of).days / 365.25
        if chain.currency == "CHF":
            value = market_risk(risk, rows, chain.spot, years, rate)
        elif fx is not None:
            sigma_fx, rho = fx
            value = market_risk(
                risk,
                rows,
                chain.spot,
                years,
                rate,
                scale=price / chain.spot,
                vol_to_chf=lambda v, f=sigma_fx, c=rho: chf_volatility(v, f, c),
                dividend=dividend,
            )
        else:
            value = None
        if value is not None:
            found.append(value)
    return MarketView(chains, fetched_on, found)
