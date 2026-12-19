"""A model of the UBS share price, for the equity plan screen: geometric Brownian motion, the
model under Black-Scholes. It shows how much the price could move; it is not a forecast.

    S_T = S_0 exp((mu - sigma^2 / 2) T + sigma sqrt(T) Z),  Z ~ N(0, 1)

- ``sigma``: the yearly volatility, measured on monthly prices (stdev of the monthly log
  returns x sqrt(12));
- ``mu``: the expected return per year, the user's assumption;
- a percentile q of the price after T years puts z_q in place of Z.

A plan cycle breaks even at vesting when its shares (bought, plus the matches kept after the
withholding) are worth what was paid for them:

    S_be = cost / (bought + notional x (1 - withholding))

The chance of a loss at vesting is the chance that the price is below S_be on the vesting day
(the employee still employed then). Its value in francs is a Black-Scholes put at strike S_be on
those shares, priced with the risk-free rate ``r``: what insuring the cycle would cost.

The screen's terms, their Black-Scholes names and formulas: docs/share_simulation.md.
"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from statistics import NormalDist, stdev

_NORMAL = NormalDist()
PERCENTILES = (0.05, 0.25, 0.5, 0.75, 0.95)


def yearly_volatility(monthly_prices: Sequence[float]) -> float | None:
    """The yearly volatility of a monthly price series; None with fewer than 3 prices."""
    returns = [
        math.log(b / a)
        for a, b in zip(monthly_prices, monthly_prices[1:], strict=False)
        if a > 0 < b
    ]
    if len(returns) < 2:
        return None
    return stdev(returns) * math.sqrt(12)


def price_at(price: float, mu: float, sigma: float, years: float, quantile: float) -> float:
    """The price after ``years`` at a percentile of the model (0.5: the median)."""
    if years <= 0:
        return price
    drift = (mu - sigma * sigma / 2) * years
    return price * math.exp(drift + sigma * math.sqrt(years) * _NORMAL.inv_cdf(quantile))


def chance_below(price: float, level: float, mu: float, sigma: float, years: float) -> float:
    """The chance that the price is below ``level`` after ``years``."""
    if years <= 0 or sigma <= 0:
        return 1.0 if price < level else 0.0
    drift = (mu - sigma * sigma / 2) * years
    return _NORMAL.cdf((math.log(level / price) - drift) / (sigma * math.sqrt(years)))


def put_value(price: float, strike: float, rate: float, sigma: float, years: float) -> float:
    """A Black-Scholes put, per share (no dividend)."""
    if years <= 0 or sigma <= 0:
        return max(strike - price, 0.0)
    root = sigma * math.sqrt(years)
    d1 = (math.log(price / strike) + (rate + sigma * sigma / 2) * years) / root
    d2 = d1 - root
    return strike * math.exp(-rate * years) * _NORMAL.cdf(-d2) - price * _NORMAL.cdf(-d1)


def break_even(cost: float, bought: float, notional: float, withholding: float) -> float | None:
    """The share price at vesting at which a cycle is worth what was paid for it."""
    shares = bought + notional * (1 - withholding)
    return cost / shares if shares > 0 and cost > 0 else None


@dataclass(frozen=True)
class Backtest:
    """The model replayed on the past: at each month, the bands it gave from what was known
    then (volatility, and the past return if chosen, on the months before), against the price
    reached ``horizon`` months later. A reliable model lands about 5 % of the outcomes below
    its 5 % line, 50 % between 25 % and 75 %, 90 % between 5 % and 95 %."""

    tests: int  # starting months (overlapping: far fewer independent periods)
    independent: int  # periods of the horizon that do not overlap
    below_5: float
    inside_25_75: float
    inside_5_95: float
    above_95: float
    chance_below_start: float  # average chance the model gave of ending below the start
    ended_below_start: float  # how often it did


def backtest(
    prices: Sequence[float],
    horizon: int,
    window: int,
    mu: float | None,
    mu_window: int | None = None,
) -> Backtest | None:
    """``prices``: monthly; ``horizon`` and ``window`` in months (window 0: every month known
    so far, at least 5 years); ``mu``: a fixed expected return, or None for the past return
    over ``mu_window`` months (default: the volatility's window)."""
    past = window if mu_window is None else mu_window
    first = max(window, past) or 60
    outcomes = []
    for start in range(first, len(prices) - horizon):
        known = prices[start - window : start + 1] if window else prices[: start + 1]
        sigma = yearly_volatility(known)
        if not sigma:
            continue
        drift = mu
        if drift is None:
            seen = prices[start - past : start + 1] if past else prices[: start + 1]
            drift = math.log(seen[-1] / seen[0]) / (len(seen) - 1) * 12 + sigma * sigma / 2
        years = horizon / 12
        s0, end = prices[start], prices[start + horizon]
        quantile = _NORMAL.cdf(
            (math.log(end / s0) - (drift - sigma * sigma / 2) * years) / (sigma * math.sqrt(years))
        )
        outcomes.append((quantile, chance_below(s0, s0, drift, sigma, years), end < s0))
    if not outcomes:
        return None
    count = len(outcomes)

    def share(test: Callable[[float], bool]) -> float:
        return sum(1 for q, _, _ in outcomes if test(q)) / count

    return Backtest(
        count,
        max(1, (count + horizon - 1) // horizon),
        share(lambda q: q < 0.05),
        share(lambda q: 0.25 <= q <= 0.75),
        share(lambda q: 0.05 <= q <= 0.95),
        share(lambda q: q > 0.95),
        sum(c for _, c, _ in outcomes) / count,
        sum(1 for _, _, b in outcomes if b) / count,
    )


@dataclass(frozen=True)
class CycleRisk:
    plan_year: int
    years: float  # to vesting
    average_price: float
    break_even: float
    shares: float  # at vesting: bought + matches kept after the withholding
    chance_loss: float  # the price below the break-even on the vesting day
    put_total: float  # what insuring the cycle against a loss would cost (CHF)


def cycle_risk(
    plan_year: int,
    years: float,
    cost: float,
    bought: float,
    notional: float,
    withholding: float,
    price: float,
    mu: float,
    sigma: float,
    rate: float,
) -> CycleRisk | None:
    level = break_even(cost, bought, notional, withholding)
    if level is None:
        return None
    shares = bought + notional * (1 - withholding)
    return CycleRisk(
        plan_year,
        years,
        cost / bought,
        level,
        shares,
        chance_below(price, level, mu, sigma, years),
        put_value(price, level, rate, sigma, years) * shares,
    )
