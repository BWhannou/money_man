"""A model of the UBS share price, for the equity plan screen: geometric Brownian motion, the
model under Black-Scholes. It shows how much the price could move; it is not a forecast.

    S_T = S_0 exp((mu - q - sigma^2 / 2) T + sigma sqrt(T) Z),  Z ~ N(0, 1)

- ``sigma``: the yearly volatility, measured on monthly prices (stdev of the monthly log
  returns x sqrt(12));
- ``mu``: the expected total return per year (price + dividends), the user's assumption;
- ``q``: the dividend yield. Dividends leave the share, so its price drifts at mu - q;
- a percentile q of the price after T years puts z_q in place of Z.

A plan cycle breaks even at vesting when its shares (bought, plus the matches kept after the
withholding) are worth what was paid for them:

    S_be = cost / (bought + notional x (1 - withholding))

The chance of a loss at vesting is the chance that the price is below S_be on the vesting day
(the employee still employed then). Its value in francs is a Black-Scholes put at strike S_be on
those shares, priced with the risk-free rate ``r`` and the dividend yield ``q`` (Merton's
extension of Black-Scholes): what insuring the cycle would cost.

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


def dividend_yield(total_return: Sequence[float], price: Sequence[float]) -> float | None:
    """The yearly dividend yield between two values of a total-return series and of the price
    series of the same share: log growth of the first minus that of the second, per year
    (12 monthly steps apart: one year)."""
    if len(total_return) != 2 or len(price) != 2 or min(*total_return, *price) <= 0:
        return None
    return math.log(total_return[1] / total_return[0]) - math.log(price[1] / price[0])


def price_at(
    price: float, mu: float, sigma: float, years: float, quantile: float, q: float = 0.0
) -> float:
    """The price after ``years`` at a percentile of the model (0.5: the median)."""
    if years <= 0:
        return price
    drift = (mu - q - sigma * sigma / 2) * years
    return price * math.exp(drift + sigma * math.sqrt(years) * _NORMAL.inv_cdf(quantile))


def chance_below(
    price: float, level: float, mu: float, sigma: float, years: float, q: float = 0.0
) -> float:
    """The chance that the price is below ``level`` after ``years``."""
    if years <= 0 or sigma <= 0:
        return 1.0 if price < level else 0.0
    drift = (mu - q - sigma * sigma / 2) * years
    return _NORMAL.cdf((math.log(level / price) - drift) / (sigma * math.sqrt(years)))


def put_value(
    price: float, strike: float, rate: float, sigma: float, years: float, q: float = 0.0
) -> float:
    """A Black-Scholes put, per share, with a continuous dividend yield ``q`` (Merton):
    the share is replaced by its forward price S_0 exp((r - q) T)."""
    if years <= 0 or sigma <= 0:
        return max(strike - price, 0.0)
    root = sigma * math.sqrt(years)
    d1 = (math.log(price / strike) + (rate - q + sigma * sigma / 2) * years) / root
    d2 = d1 - root
    return strike * math.exp(-rate * years) * _NORMAL.cdf(-d2) - price * math.exp(
        -q * years
    ) * _NORMAL.cdf(-d1)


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
    q: float = 0.0,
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
        chance_below(price, level, mu, sigma, years, q),
        put_value(price, level, rate, sigma, years, q) * shares,
    )


# --- The market's view: listed options (data/option_prices.py) -------------------------------


def black76_put(forward: float, strike: float, rate: float, sigma: float, years: float) -> float:
    """A put on the forward price (Black 76): the same as Merton's put with
    forward = S_0 exp((r - q) T)."""
    if years <= 0 or sigma <= 0:
        return max(strike - forward, 0.0) * math.exp(-rate * max(years, 0.0))
    root = sigma * math.sqrt(years)
    d1 = (math.log(forward / strike) + sigma * sigma / 2 * years) / root
    d2 = d1 - root
    return math.exp(-rate * years) * (strike * _NORMAL.cdf(-d2) - forward * _NORMAL.cdf(-d1))


def implied_volatility(
    forward: float, strike: float, rate: float, years: float, put: float
) -> float | None:
    """The volatility at which Black 76 gives the market's put price; None if no volatility
    does (a price below its intrinsic value, or above the discounted strike)."""
    low, high = 0.005, 3.0
    if (
        not black76_put(forward, strike, rate, low, years)
        < put
        < black76_put(forward, strike, rate, high, years)
    ):
        return None
    for _ in range(80):
        middle = (low + high) / 2
        if black76_put(forward, strike, rate, middle, years) < put:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def implied_forward(
    rows: Sequence[tuple[float, float | None, float | None]], spot: float, rate: float, years: float
) -> float:
    """The forward price the market uses, from put-call parity C - P = (F - K) exp(-rT) on the
    three strikes closest to the spot that have both prices (their median); without any,
    the spot grown at the rate."""
    pairs = sorted(
        ((k, c, p) for k, c, p in rows if c is not None and p is not None),
        key=lambda row: abs(row[0] - spot),
    )[:3]
    if not pairs:
        return spot * math.exp(rate * years)
    forwards = sorted(k + (c - p) * math.exp(rate * years) for k, c, p in pairs)
    return forwards[len(forwards) // 2]


def volatility_at(points: Sequence[tuple[float, float]], strike: float) -> float | None:
    """The implied volatility at ``strike``, linear between the listed strikes around it (the
    nearest one outside their range): (strike, volatility) points."""
    ordered = sorted(points)
    if not ordered:
        return None
    if strike <= ordered[0][0]:
        return ordered[0][1]
    if strike >= ordered[-1][0]:
        return ordered[-1][1]
    for (k0, v0), (k1, v1) in zip(ordered, ordered[1:], strict=False):
        if k0 <= strike <= k1:
            return v0 + (v1 - v0) * (strike - k0) / (k1 - k0)
    return None


def chf_volatility(usd: float, fx: float, correlation: float) -> float:
    """The volatility in CHF of a share whose USD volatility is ``usd``: the USD price is the
    CHF price times the CHF in USD, so usd^2 = chf^2 + fx^2 + 2 rho chf fx; solved for chf."""
    root = (correlation * fx) ** 2 - fx * fx + usd * usd
    return max(-correlation * fx + math.sqrt(max(root, 0.0)), 0.0)


@dataclass(frozen=True)
class MarketRisk:
    plan_year: int
    expiry_years: float
    forward: float  # at the expiry, in CHF
    dividend: float  # the yield the forward implies: r - ln(F / S) / T
    volatility: float  # implied, at the break-even
    put_per_share: float  # at the break-even and the vesting date, at that volatility
    put_total: float
    chance_loss: float  # N(-d2): the risk-neutral chance (includes the insurance premium)
    listed_strike: float  # the listed put nearest the break-even
    listed_put: float  # its price per share
    contracts: int  # of 100 shares, to cover the shares at vesting
    contracts_cost: float


def market_risk(
    risk: CycleRisk,
    rows: Sequence[tuple[float, float | None, float | None]],
    spot: float,
    expiry_years: float,
    rate: float,
    scale: float = 1.0,
    vol_to_chf: Callable[[float], float] | None = None,
    dividend: float | None = None,
) -> MarketRisk | None:
    """A cycle valued with the market's volatility and forward. ``rows``: (strike, call, put)
    in the chain's currency, ``spot`` likewise; ``scale``: CHF per unit of that currency;
    ``vol_to_chf``: converts an implied volatility to CHF (a USD chain); ``dividend``: the
    yield to use instead of the one the forward implies (a USD forward holds USD rates)."""
    if expiry_years <= 0 or not rows:
        return None
    forward = implied_forward(rows, spot, rate, expiry_years)
    points = []
    for strike, _, put in rows:
        if put is None:
            continue
        sigma = implied_volatility(forward, strike, rate, expiry_years, put)
        if sigma is not None:
            points.append((strike * scale, vol_to_chf(sigma) if vol_to_chf else sigma))
    sigma = volatility_at(points, risk.break_even)
    if sigma is None:
        return None
    chf_spot = spot * scale
    if dividend is None:
        dividend = rate - math.log(forward / spot) / expiry_years
    to_vesting = chf_spot * math.exp((rate - dividend) * risk.years)
    put = black76_put(to_vesting, risk.break_even, rate, sigma, risk.years)
    d2 = (math.log(to_vesting / risk.break_even) - sigma * sigma / 2 * risk.years) / (
        sigma * math.sqrt(risk.years)
    )
    listed = min(
        ((k * scale, p * scale) for k, _, p in rows if p is not None),
        key=lambda row: abs(row[0] - risk.break_even),
    )
    contracts = math.ceil(risk.shares / 100)
    return MarketRisk(
        risk.plan_year,
        expiry_years,
        chf_spot * math.exp((rate - dividend) * expiry_years),
        dividend,
        sigma,
        put,
        put * risk.shares,
        _NORMAL.cdf(-d2),
        listed[0],
        listed[1],
        contracts,
        listed[1] * 100 * contracts,
    )
