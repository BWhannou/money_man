"""The stress test of the Financial Freedom date (ROADMAP Phase 6b step 1): figures by hand."""

from dataclasses import replace
from datetime import date

import pytest

from money_man.engine.freedom import FreedomInputs, Holding, freedom
from money_man.engine.freedom_stress import stress_rows, together, with_value
from money_man.services.freedom_budget import BudgetPlan
from money_man.ui.freedom_stress_view import break_text, value_text, year_text

# Nothing grows: 1'200'000 today, 30'000 a year needed at 4 % = 750'000.
INPUTS = FreedomInputs(
    today=date(2030, 1, 1),
    target=date(2033, 12, 31),
    retirement=date(2034, 1, 1),
    spending_minor=40_000_00,
    pension_minor=10_000_00,
    withdrawal_rate=0.04,
    inflation=0.0,
    salary_growth=0.0,
    holdings=[Holding("a", "A", 1_200_000_00, 0.0)],
)


def test_the_break_even_of_each_assumption() -> None:
    rows = {r.stress.key: r for r in stress_rows(INPUTS)}
    assert "contributions" not in rows  # nothing mandatory
    assert rows["withdrawal"].breaks_at == pytest.approx(0.025, abs=1e-5)  # 30'000 / 1'200'000
    assert rows["spending"].breaks_at == pytest.approx(58_000_00, rel=1e-5)  # 48'000 + 10'000
    assert rows["avs"].breaks_at is None  # 40'000 / 4 % = 1'000'000 without any
    assert rows["values"].breaks_at == pytest.approx(0.625, abs=1e-5)  # 750 / 1'200
    # 750'000 x (1 + i)^4 = 1'200'000: i = 1.6^(1/4) - 1 = 12.468 %.
    assert rows["inflation"].breaks_at == pytest.approx(0.12468, abs=1e-4)
    assert rows["salary"].breaks_at is None  # no money goes in
    assert rows["values"].gap_minor == 90_000_00  # 840'000 - 750'000
    assert break_text(rows["avs"]) == "not by itself"
    assert break_text(rows["values"]) == "38 % lower"
    assert break_text(rows["spending"]) == "58'000"
    assert value_text(rows["returns"].stress, -0.01) == "1 point lower"
    assert year_text(rows["values"].reached, INPUTS) == "already"


def test_already_missed_and_contributions_that_stop() -> None:
    poor = replace(INPUTS, holdings=[Holding("a", "A", 100_000_00, 0.0, 1_000_00, 1_000_00)])
    rows = {r.stress.key: r for r in stress_rows(poor)}
    assert all(break_text(r) == "already missed" for r in rows.values())
    assert year_text(rows["contributions"].reached, poor) == "not by 65"
    # 747'000 + 1'000 a year for 4 years reaches 750'000 only while they go on.
    just = replace(INPUTS, holdings=[Holding("a", "A", 747_000_00, 0.0, 1_000_00, 1_000_00)])
    just = replace(just, target=date(2031, 12, 31))
    rows = {r.stress.key: r for r in stress_rows(just)}
    assert break_text(rows["contributions"]) == "if they stop"


def test_the_salary_growth_lowers_the_money_that_goes_in() -> None:
    saver = replace(INPUTS, holdings=[Holding("a", "A", 0, 0.0, 100_000_00)])
    flat = freedom(saver).target.projected_minor
    # 100'000 raised by -50 % a year: 100 + 50 + 25 + 12.5 thousand.
    halved = freedom(with_value(saver, "salary", -0.5)).target.projected_minor
    assert flat == pytest.approx(400_000_00, rel=0.002)
    assert halved == pytest.approx(187_500_00, rel=0.002)


def test_the_budget_follows_the_assumptions() -> None:
    plan = BudgetPlan(2030, 100_000_00, 60_000_00, {2031: 5_000_00}, {2030: 1_000_00}, (0,))
    assert plan.money_in(INPUTS)[2030] == 39_000_00
    assert plan.money_in(INPUTS)[2031] == 35_000_00
    moved = with_value(with_value(INPUTS, "salary", 0.01), "inflation", 0.05)
    assert plan.money_in(moved)[2031] == 101_000_00 - 63_000_00 - 5_000_00
    assert plan.apply(moved).money_in[2031] == [33_000_00]


def test_several_together() -> None:
    result = together(INPUTS, {"withdrawal": 0.03, "spending": 46_000_00.0, "returns": 0.0})
    assert result.need_minor == 1_200_000_00 and result.gap_minor == 0
    assert together(INPUTS, {"withdrawal": 0.03, "spending": 49_000_00.0}).gap_minor < 0
