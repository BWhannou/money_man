"""Employer-share risk: stress cases, loss odds and the switch to a world index."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from money_man.data.database import MIGRATIONS, Database
from money_man.data.repository import Repository
from money_man.engine.employer_risk import (
    JobLoss,
    dividend_yield,
    frequency_below,
    loss_odds,
    stress_cases,
    switch_stats,
    unemployment_pay,
    window_returns,
    world_in_chf,
)


def months(first_year: int, count: int) -> list[str]:
    return [f"{first_year + i // 12}-{i % 12 + 1:02d}" for i in range(count)]


def test_stress_cases() -> None:
    job = JobLoss(rate=0.7, months=18)
    bad, crisis, failure = stress_cases(30_000_00, 6_000_00, 5_000_00, 10_000_00, job)
    assert (bad.shares_minor, bad.contingent_minor, bad.income_minor) == (-9_000_00, -1_800_00, 0)
    assert crisis.contingent_minor == -(4_200_00 + 5_000_00)  # matches -70 %, bonus lost
    assert failure.contingent_minor == -(6_000_00 + 5_000_00)  # all matches lost with the job
    assert failure.income_minor == -3_000_00 * 18  # 30 % of the salary for 18 months
    assert failure.total_minor == -28_500_00 - 11_000_00 - 54_000_00


def test_unemployment_pay_is_capped() -> None:
    job = JobLoss(rate=0.7, months=18, insured_cap_minor=12_350_00)
    assert unemployment_pay(10_000_00, job) == 7_000_00
    assert unemployment_pay(20_000_00, job) == round(0.7 * 12_350_00)


def test_frequency_and_windows() -> None:
    keys = months(2000, 25)
    series = {k: 100.0 for k in keys}
    series[keys[12]] = 50.0  # one window loses half, the next gains it back
    assert len(window_returns(series)) == 13
    assert frequency_below(series, 0.3) == pytest.approx(1 / 13)
    assert frequency_below({}, 0.3) is None


def test_loss_odds_are_seeded_and_sensible() -> None:
    keys = months(2000, 120)
    rising = {k: 1.01**i for i, k in enumerate(keys)}
    [one, three] = loss_odds(rising, paths=500)
    assert one.below_20 == 0 and one.median == pytest.approx(1.01**12 - 1)
    assert three.median == pytest.approx(1.01**36 - 1)
    choppy = {k: (1.0 if i % 2 else 0.7) * 1.002**i for i, k in enumerate(keys)}
    assert loss_odds(choppy, paths=300) == loss_odds(choppy, paths=300)  # same seed, same draws
    assert loss_odds({k: 1.0 for k in keys[:5]}) == []  # too short


def test_world_in_chf_and_its_dividends() -> None:
    keys = months(2010, 37)
    index = {k: 100 * 1.005**i for i, k in enumerate(keys)}
    fx = {k: 1.0 for k in keys}
    fx[keys[-1]] = 0.9  # the dollar falls 10 % against the franc at the end
    world = world_in_chf(index, fx, 0.0)
    assert world[keys[-1]] == pytest.approx(1.005**36 * 0.9)
    fund = {k: v * 1.02 ** (i / 12) for i, (k, v) in enumerate(index.items())}
    assert dividend_yield(fund, index) == pytest.approx(0.02)
    assert dividend_yield(fund, {k: index[k] for k in keys[:10]}) is None


def test_switch_stats() -> None:
    keys = months(2004, 13 * 12)
    index = {k: 1.005**i for i, k in enumerate(keys)}
    share = dict(index)
    for k in keys:  # the share falls 60 % in 2008, then follows the index
        if k >= "2008-06":
            share[k] = index[k] * 0.4
    stats = switch_stats(share, index)
    assert stats is not None and stats.windows == len(keys) - 12
    assert stats.crash_windows == 12  # every window across the fall
    assert stats.crash_gap == pytest.approx(1.005**12 - 0.4 * 1.005**12, rel=1e-6)
    assert stats.median_gap == pytest.approx(0)
    assert [p.first_year for p in stats.periods] == [2005, 2008, 2013]
    assert switch_stats(share, {k: index[k] for k in keys[:10]}) is None


def test_market_history_is_stored_and_replaced(tmp_path: Path) -> None:
    with Database(tmp_path / "old.sqlite3") as database:
        database.migrate([m for m in MIGRATIONS if m[0] < "022"])
        assert database.migrate()[0] == "022_market_history"
        repository = Repository(database)
        rows = [("2026-10", Decimal("1.5")), ("2026-11", Decimal("1.6"))]
        assert repository.replace_market_history("X", rows, "yahoo", date(2026, 12, 17)) == 2
        repository.replace_market_history("X", rows[1:], "yahoo", date(2026, 12, 18))
        assert repository.market_history("X") == {"2026-11": 1.6}
        assert repository.market_history_info() == {"X": ("2026-11", "2026-11", "2026-12-18")}
