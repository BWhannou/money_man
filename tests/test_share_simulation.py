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


def test_dividends_lower_the_price_and_raise_the_put() -> None:
    from money_man.engine.share_simulation import dividend_yield

    # Total return +10 %, price +7 %: about 3 % of dividends.
    assert dividend_yield([100, 110], [50, 53.5]) == pytest.approx(math.log(1.1) - math.log(1.07))
    assert dividend_yield([100], [50]) is None
    q = 0.03
    assert price_at(40, 0.06, 0.3, 2, 0.5, q) == pytest.approx(
        40 * math.exp((0.06 - q - 0.045) * 2)
    )
    assert put_value(40, 32, 0.005, 0.28, 2.5, q) > put_value(40, 32, 0.005, 0.28, 2.5)
    # Put-call parity with dividends: C - P = S e^(-qT) - K e^(-rT).
    s, k, r, sigma, t = 40.0, 32.0, 0.005, 0.28, 2.5
    from statistics import NormalDist

    n = NormalDist().cdf
    d1 = (math.log(s / k) + (r - q + sigma**2 / 2) * t) / (sigma * math.sqrt(t))
    d2 = d1 - sigma * math.sqrt(t)
    call = s * math.exp(-q * t) * n(d1) - k * math.exp(-r * t) * n(d2)
    put = put_value(s, k, r, sigma, t, q)
    assert call - put == pytest.approx(s * math.exp(-q * t) - k * math.exp(-r * t))


def test_the_market_volatility_and_forward_are_found_back() -> None:
    from money_man.engine.share_simulation import (
        CycleRisk,
        black76_put,
        chf_volatility,
        implied_forward,
        implied_volatility,
        market_risk,
    )

    # Invented chain: forward 38, rate 1 %, 2 years, flat 30 % volatility.
    f, r, t, sigma = 38.0, 0.01, 2.0, 0.3
    rows = []
    for k in (24.0, 28.0, 32.0, 36.0, 40.0, 44.0):
        put = black76_put(f, k, r, sigma, t)
        call = put + (f - k) * math.exp(-r * t)  # put-call parity
        rows.append((k, call, put))
    assert implied_forward(rows, 40.0, r, t) == pytest.approx(f)
    assert implied_volatility(f, 32.0, r, t, rows[2][2]) == pytest.approx(sigma, abs=1e-6)
    assert implied_volatility(f, 32.0, r, t, 0.0) is None
    risk = CycleRisk(2025, 1.5, 30.0, 30.0, 250.0, 0.2, 100.0)
    market = market_risk(risk, rows, 40.0, t, r)
    assert market is not None
    assert market.volatility == pytest.approx(sigma, abs=1e-6)
    assert market.dividend == pytest.approx(r - math.log(f / 40.0) / t)
    assert (market.listed_strike, market.contracts) == (28.0, 3)
    assert market.contracts_cost == pytest.approx(rows[1][2] * 300)
    # No FX moves: the volatility is the same in both currencies.
    assert chf_volatility(0.3, 0.0, 0.0) == pytest.approx(0.3)
    # usd^2 = chf^2 + fx^2 + 2 rho chf fx, solved back.
    chf, fx, rho = 0.28, 0.08, 0.1
    usd = math.sqrt(chf**2 + fx**2 + 2 * rho * chf * fx)
    assert chf_volatility(usd, fx, rho) == pytest.approx(chf)


def test_eurex_chains_take_the_expiry_after_each_vesting() -> None:
    from datetime import date

    from money_man.data.option_prices import chains_from_json, chains_to_json, eurex_chains

    asked = []

    def get(url: str) -> dict:  # invented responses, the shape of eurex.com's JSON
        asked.append(url)
        if "overview" in url:
            return {
                "header": {"underlyingClosingPrice": 40.0, "tradingDates": ["17-12-2026 12:00"]},
                "dataRows": [
                    {"date": "20270319", "contractType": "M"},
                    {"date": "20270326", "contractType": "W"},
                    {"date": "20280616", "contractType": "M"},
                ],
            }
        return {
            "dataRowsCall": [{"strike": 30.0, "dSettle": 11.0}, {"strike": 34.0, "dSettle": 0}],
            "dataRowsPut": [{"strike": 30.0, "dSettle": 1.5}, {"strike": 34.0, "dSettle": 2.5}],
        }

    chains = eurex_chains([date(2027, 3, 1), date(2028, 3, 1)], get)
    assert chains is not None
    assert [c.expiry for c in chains] == [date(2027, 3, 19), date(2028, 6, 16)]
    assert chains[0].as_of == date(2026, 12, 17) and chains[0].spot == 40.0
    assert [(r.strike, r.call, r.put) for r in chains[0].rows] == [
        (30.0, 11.0, 1.5),
        (34.0, None, 2.5),
    ]
    assert "productdate=20280616" in asked[-1] and "busdate=20261217" in asked[-1]
    restored, fetched = chains_from_json(chains_to_json(chains, date(2026, 12, 19)))
    assert restored == chains and fetched == date(2026, 12, 19)
    assert eurex_chains([date(2027, 3, 1)], lambda url: {}) is None  # a changed page
