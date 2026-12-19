"""Inputs of the UBS share price simulation (engine/share_simulation.py) from the database."""

import math
from dataclasses import dataclass
from datetime import date

from ..data.repository import Repository
from ..engine.share_simulation import CycleRisk, cycle_risk, yearly_volatility
from .employer_risk import UBS_SERIES
from .investments import EquitySummary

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


def risk_free(repository: Repository) -> float:
    stored = repository.get_setting(RATE_KEY)
    return float(stored) if stored else DEFAULT_RATE


def cycle_risks(summary: EquitySummary, mu: float, sigma: float, rate: float) -> list[CycleRisk]:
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
        )
        if risk is not None:
            found.append(risk)
    return found
