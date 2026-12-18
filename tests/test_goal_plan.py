"""A yearly goal's plan (docs/goals.md, "Milestones"): the spread, the fallback, the
expected value at a date, and the status. Invented figures."""

from datetime import date

import pytest

from money_man.engine.goal_plan import (
    AHEAD,
    BEHIND,
    ON_TRACK,
    make_plan,
    shares,
    status,
    straight_plan,
    year_months,
)
from money_man.models.month import Month

MONTHS = year_months(2027)


def test_the_forecast_shape_is_kept() -> None:
    # A bonus in March: a third of the year's progress lands in that month.
    path = [100, 200, 600, 700, 800, 900, 1000, 1100, 1200, 1300, 1400, 1500]
    found, linear = shares(path, 1)
    assert not linear
    assert found[1] == pytest.approx(200 / 1500) and found[2] == pytest.approx(600 / 1500)
    assert found[-1] == 1.0


@pytest.mark.parametrize(
    "path",
    [
        [100, 0, -50, -100],  # never gets there
        [0, 0, 0, 0],  # flat
        [500, 900, 700, 1000],  # backwards by 20 % of the way
    ],
)
def test_a_shape_that_does_not_lead_to_the_target_becomes_a_line(path) -> None:
    found, linear = shares(path, 1)
    assert linear and found == (0.25, 0.5, 0.75, 1.0)


def test_a_small_step_back_is_kept_and_a_debt_falls() -> None:
    found, linear = shares([500, 950, 900, 1000], 1)  # 5 % back: kept
    assert not linear and found[2] == pytest.approx(0.9)
    found, linear = shares([-100, -200, -300, -400], -1)  # a debt repaid
    assert not linear and found == (0.25, 0.5, 0.75, 1.0)


def test_plan_made_before_the_year() -> None:
    path = [("2026-12", 999)] + [(str(m), 100 * (i + 1)) for i, m in enumerate(MONTHS)]
    plan = make_plan("g", 2027, date(2026, 12, 20), date(2026, 12, 15), 0, path, 1)
    assert plan.months == tuple(MONTHS)  # December 2026 is the run-up only
    target = 24000_00
    assert plan.expected_month_end(target, Month(2027, 6)) == 12000_00
    assert plan.expected_month_end(target, Month(2027, 12)) == target
    assert plan.expected_month_end(target, Month(2026, 12)) == 0
    # Mid-month: between the two month-ends, by day (June: 30 days).
    assert plan.expected_on(target, date(2027, 7, 15)) == 12000_00 + round(2000_00 * 15 / 31)
    assert plan.expected_on(target, date(2026, 12, 31)) == 0


def test_plan_made_during_the_year_keeps_what_is_done() -> None:
    # Made on 15 May: 10'000 done; the forecast adds the same each month from June.
    path = [(str(m), 1000 * (i + 1)) for i, m in enumerate(MONTHS[5:])]
    plan = make_plan("g", 2027, date(2027, 5, 16), date(2027, 5, 15), 10000_00, path, 1)
    assert plan.months == tuple(MONTHS[5:])
    target = 31000_00  # 21'000 left over 7 months: 3'000 a month
    assert plan.expected_month_end(target, Month(2027, 3)) == 10000_00
    assert plan.expected_month_end(target, Month(2027, 5)) == 10000_00
    assert plan.expected_month_end(target, Month(2027, 6)) == 13000_00
    assert plan.expected_month_end(target, Month(2027, 12)) == target
    assert plan.expected_on(target, date(2027, 5, 10)) == 10000_00
    # The target edited later: the shape stays, the amounts follow.
    assert plan.expected_month_end(38000_00, Month(2027, 6)) == 14000_00


def test_straight_plan_and_saved_path() -> None:
    plan = straight_plan("g", 2027, date(2026, 12, 20), date(2026, 12, 15), 0)
    assert plan.linear and plan.expected_month_end(1200_00, Month(2027, 1)) == 100_00
    path = [(str(m), 0) for m in MONTHS]
    plan = make_plan("g", 2027, date(2026, 12, 20), date(2026, 12, 15), 0, path, 1, list(range(12)))
    assert plan.linear  # flat forecast: a straight line
    assert plan.expected_saved(Month(2027, 3)) == 2 and plan.expected_saved(Month(2026, 12)) == 0


def test_status_bands() -> None:
    # 2 % of a 40'000 target is 800.
    assert status(20000_00, 19000_00, 40000_00, 1) == (AHEAD, 1000_00)
    assert status(20000_00, 20500_00, 40000_00, 1) == (ON_TRACK, -500_00)
    assert status(20000_00, 21000_00, 40000_00, 1) == (BEHIND, -1000_00)
    # A debt: a lower balance than planned is ahead.
    assert status(-12000_00, -10000_00, -20000_00, -1) == (AHEAD, 2000_00)
