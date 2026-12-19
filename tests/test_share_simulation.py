"""The share price model and the break-even of a plan cycle. Invented figures."""

import math

import pytest

from money_man.engine.share_simulation import (
    break_even,
    chance_below,
    cycle_risk,
    price_at,
    put_value,
    yearly_volatility,
)


def test_volatility_is_the_monthly_stdev_made_yearly() -> None:
    prices = [100.0, 110.0, 99.0, 108.9]  # +10 %, -10 %, +10 %
    returns = [math.log(1.1), math.log(0.9), math.log(1.1)]
    mean = sum(returns) / 3
    monthly = math.sqrt(sum((r - mean) ** 2 for r in returns) / 2)
    assert yearly_volatility(prices) == pytest.approx(monthly * math.sqrt(12))
    assert yearly_volatility([100.0, 101.0]) is None


def test_percentiles_and_the_chance_below() -> None:
    # Median after T years: S0 exp((mu - sigma^2 / 2) T).
    assert price_at(40, 0.06, 0.3, 3, 0.5) == pytest.approx(40 * math.exp((0.06 - 0.045) * 3))
    low, high = price_at(40, 0.06, 0.3, 3, 0.05), price_at(40, 0.06, 0.3, 3, 0.95)
    assert low < 40 < high
    assert chance_below(40, low, 0.06, 0.3, 3) == pytest.approx(0.05)
    assert chance_below(40, 40, 0.0, 0.3, 1) > 0.5  # the median drifts down by sigma^2 / 2


def test_put_matches_put_call_parity() -> None:
    s, k, r, sigma, t = 40.0, 32.0, 0.005, 0.28, 2.2
    put = put_value(s, k, r, sigma, t)
    d1 = (math.log(s / k) + (r + sigma**2 / 2) * t) / (sigma * math.sqrt(t))
    d2 = d1 - sigma * math.sqrt(t)
    from statistics import NormalDist

    n = NormalDist().cdf
    call = s * n(d1) - k * math.exp(-r * t) * n(d2)
    assert call - put == pytest.approx(s - k * math.exp(-r * t))
    assert put_value(30, 32, r, sigma, 0) == 2  # at expiry: what is missing


def test_a_cycle_breaks_even_with_its_matches_after_withholding() -> None:
    # 300 shares bought for 9'000 (30 each), 100 matches, 40 % withheld: 360 shares kept.
    assert break_even(9000, 300, 100, 0.4) == pytest.approx(25)
    assert break_even(9000, 300, 100, 0.0) == pytest.approx(22.5)  # 3/4 of the price
    risk = cycle_risk(2025, 1.0, 9000, 300, 100, 0.4, 30, 0.05, 0.3, 0.005)
    assert risk is not None and risk.shares == pytest.approx(360)
    assert risk.chance_loss == pytest.approx(chance_below(30, 25, 0.05, 0.3, 1.0))
    assert risk.put_total == pytest.approx(put_value(30, 25, 0.005, 0.3, 1.0) * 360)


def test_backtest_counts_where_the_outcomes_landed() -> None:
    from money_man.engine.share_simulation import backtest

    # Invented series: alternating +5 % / -5 % months, then a steady rise.
    prices = [100.0]
    for i in range(119):
        prices.append(prices[-1] * (1.05 if i % 2 else 0.95))
    result = backtest(prices, 12, 60, 0.0)
    assert result is not None
    assert result.tests == len(prices) - 12 - 60
    assert result.independent == (result.tests + 11) // 12
    total = result.below_5 + (result.inside_5_95) + result.above_95
    assert total == pytest.approx(1.0)
    assert 0 <= result.ended_below_start <= 1
    assert backtest(prices[:65], 12, 60, 0.0) is None
