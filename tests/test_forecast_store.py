"""Forecast storage, goals import, the service and the screen (docs/forecast.md); invented
figures."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import flet as ft
import pytest
from test_ui_headless import app, find, press, view, walk  # noqa: F401

from money_man.data.database import Database
from money_man.data.errors import RefusedChangeError
from money_man.data.goals_import import read_goals
from money_man.data.payslip_import import Payslip
from money_man.data.repository import Repository
from money_man.engine.forecast import BASELINE, Assumptions
from money_man.engine.goals import Goal
from money_man.models.account import AccountSide
from money_man.models.month import Month
from money_man.services.forecast import forecast_inputs, forecast_scenarios, goal_views


def _slip(month: str, net: int) -> Payslip:
    return Payslip(
        date.fromisoformat(month + "-01"),
        date.fromisoformat(month + "-25"),
        gross_minor=net + 2000_00,
        social_minor=1700_00,
        pension_minor=400_00,
        equity_minor=300_00,
        net_pay_minor=net,
        source_ref=f"Payslip {month}",
    )


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "m.sqlite3", backup_dir=tmp_path / "b") as database:
        database.migrate()
        yield Repository(database)


def _setup(repo: Repository) -> dict[str, str]:
    ids = {
        "cash": repo.create_account("Current (0.5%)", AccountSide.ASSET, "cash", "Cash"),
        "fund": repo.create_account("Fund", AccountSide.ASSET, "investment", "Investments"),
        "house": repo.create_account("House", AccountSide.ASSET, "investment", "Investments"),
        "p2": repo.create_account("Pillar 2", AccountSide.ASSET, "retirement", "Pension"),
        "p3": repo.create_account("Pillar 3a", AccountSide.ASSET, "retirement", "Pension"),
    }
    repo.set_balance(date(2025, 12, 31), ids["cash"], 5000_00)
    repo.set_balance(date(2025, 12, 31), ids["house"], 10000_00)
    for key, amount in (("cash", 8000_00), ("fund", 20000_00), ("house", 14000_00)):
        repo.set_balance(date(2026, 11, 30), ids[key], amount)
    repo.set_balance(date(2026, 11, 30), ids["p2"], 50000_00)
    repo.set_balance(date(2026, 11, 30), ids["p3"], 10000_00)
    months = [f"2025-{m:02d}" for m in range(12, 13)] + [f"2026-{m:02d}" for m in range(1, 12)]
    repo.commit_payslips([_slip(m, 9000_00 if m == "2026-02" else 6000_00) for m in months])
    repo.add_fixed_cost("Rent", "spending", "Housing", 2000_00, "monthly", Month(2025, 1))
    repo.add_fixed_cost("3a", "saving", None, 600_00, "monthly", Month(2025, 1), None, 1, ids["p3"])
    return ids


def test_the_net_pay_and_its_contributions_come_from_the_same_payslip(repo: Repository) -> None:
    _setup(repo)
    december = replace(
        _slip("2026-12", 5700_00), gross_minor=8000_00, equity_minor=600_00
    )  # 300 more to the shares
    repo.commit_payslips([december])
    inputs = forecast_inputs(repo, today=date(2026, 12, 28))
    assert inputs is not None
    assert (inputs.salary_minor, inputs.equity_minor) == (5700_00, 600_00)
    # The bonus month as the latest payslip is not usual: the medians.
    bonus = replace(_slip("2027-02", 9000_00), gross_minor=12700_00, equity_minor=2000_00)
    repo.commit_payslips([_slip("2027-01", 6000_00), bonus])
    inputs = forecast_inputs(repo, today=date(2027, 2, 27))
    assert inputs is not None and (inputs.salary_minor, inputs.equity_minor) == (6000_00, 300_00)


def test_valuation_scenarios_and_goals_storage(repo: Repository) -> None:
    ids = _setup(repo)
    repo.set_account_valuation(ids["fund"], "equities", 0.08)
    assert repo.account_valuations() == {ids["fund"]: ("equities", 0.08)}
    with pytest.raises(RefusedChangeError):
        repo.set_account_valuation(ids["fund"], "magic", None)
    repo.clear_account_valuation(ids["fund"])
    assert repo.account_valuations() == {}

    base = Assumptions(salary_growth=0.02, allocation={ids["fund"]: 1.0}, horizon_years=5)
    repo.save_forecast_assumptions(base)
    assert repo.forecast_assumptions() == base
    first = repo.save_scenario("Crash", Assumptions(returns={"equities": -0.1}))
    assert repo.save_scenario("Crash", Assumptions()) == first  # replaced, same id
    assert [n for _, n, _ in repo.saved_scenarios()] == ["Crash"]
    with pytest.raises(RefusedChangeError):
        repo.save_scenario("Baseline", Assumptions())
    repo.delete_scenario(first)
    assert repo.saved_scenarios() == []

    with pytest.raises(RefusedChangeError):
        repo.save_goal(Goal("", "House", "account_growth", ids["house"], 5000_00))  # no start
    with pytest.raises(RefusedChangeError):
        repo.save_goal(Goal("", "NW", "net_worth", None, 100_00, 50_00))  # stretch short
    goal_id = repo.save_goal(
        Goal("", "House", "account_growth", ids["house"], 5000_00, None, date(2026, 1, 1))
    )
    assert repo.goals()[0].id == goal_id
    assert repo.fixed_costs()[0].target_account_id in (None, ids["p3"])
    saving = next(c for c in repo.fixed_costs() if c.kind == "saving")
    assert saving.target_account_id == ids["p3"]
    rent = next(c for c in repo.fixed_costs() if c.kind == "spending")
    with pytest.raises(RefusedChangeError):
        repo.set_fixed_cost_target(rent.id, ids["p3"])


def test_goals_read_from_the_objectives_rows() -> None:
    accounts = [("a1", "Investment for Driving"), ("a2", "House"), ("a3", "UBS saving account")]
    rows = [
        (None, None, None),
        ("driving portfolio", 4000, None),
        ("Increase Net Worth", 60000, 80000),
        ("save for a house (focus on 'Investments' sheet)", 25000, None),
        ("send money to family", 3000, None),
    ]
    staged = read_goals(rows, 2026, accounts)
    got = {g.name: g for g in staged.goals}
    assert staged.skipped == ["send money to family"]
    driving = got["driving portfolio"]
    assert (driving.metric, driving.account_id, driving.target_minor) == (
        "account_balance",
        "a1",
        4000_00,
    )
    assert driving.deadline == date(2026, 12, 31) and driving.period_start is None
    nw = got["Increase Net Worth"]
    assert (nw.metric, nw.stretch_minor, nw.period_start) == (
        "net_worth_increase",
        80000_00,
        date(2026, 1, 1),
    )
    house = got["save for a house"]
    assert (house.metric, house.account_id) == ("account_growth", "a2")
    assert read_goals(rows, 2026, accounts).goals[0].id == driving.id  # stable: re-import updates


def test_inputs_scenarios_and_goal_views(repo: Repository) -> None:
    ids = _setup(repo)
    repo.save_forecast_assumptions(Assumptions(allocation={ids["fund"]: 1.0}, horizon_years=3))
    inputs = forecast_inputs(repo, today=date(2026, 12, 15))
    assert inputs is not None and inputs.start == date(2026, 11, 30)
    assert inputs.cash_account_id == ids["cash"]
    assert inputs.salary_minor == 6000_00 and inputs.bonus == (2, 3000_00)
    assert (inputs.pension_minor, inputs.equity_minor) == (400_00, 300_00)
    assert inputs.pension_account_id == ids["p2"]
    methods = {a.id: a.method for a in inputs.accounts}
    assert methods[ids["p3"]] == "pension_3a" and methods[ids["fund"]] == "equities"

    results = forecast_scenarios(repo, inputs)
    assert [r.name for r in results] == ["Pessimistic", BASELINE, "Optimistic"]
    assert len(results[1].months) == 36 and results[1].months[0] == "2026-12"
    assert results[0].net_worth[-1] < results[1].net_worth[-1] < results[2].net_worth[-1]
    assert all(a.check() for a in results[1].audit.values())
    assert sum(results[1].invested) > 0  # surplus went to the fund

    repo.save_goal(
        Goal("", "House", "account_growth", ids["house"], 3000_00, 5000_00, date(2026, 1, 1))
    )
    repo.save_goal(Goal("", "Fund", "account_balance", ids["fund"], 40000_00))
    views = {v.status.goal.name: v for v in goal_views(repo, results)}
    house = views["House"]
    assert house.status.baseline_minor == 10000_00  # the balance sheet on or before the start
    assert house.status.current_minor == 4000_00 and house.reached_now
    fund = views["Fund"]
    assert not fund.reached_now and fund.target_month[BASELINE] is not None
    assert fund.target_month["Optimistic"] <= fund.target_month[BASELINE]


def test_forecast_screen(app) -> None:  # noqa: F811
    context, page, ids = app
    context.show(view("Forecast"))
    texts = [str(c.value) for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "Net worth by scenario" in texts and "Audit by account" in texts
    assert any(t.startswith("No allocation yet") for t in texts)

    press(find(context.body.content, ft.OutlinedButton, "Set the weights"))
    find(page.open_alert, ft.TextField, "Fund").value = "100"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "Allocation saved." and not page.open_alerts
    assert context.read(lambda r: r.forecast_assumptions().allocation) == {ids["fund"]: 100.0}

    # Goals moved to the Goals screen; the Forecast screen points to it.
    press(find(context.body.content, ft.OutlinedButton, "Open Goals"))
    assert context.state.view == view("Goals")
    press(find(context.body.content, ft.OutlinedButton, "Add goal"))
    find(page.open_alert, ft.TextField, "Name").value = "Half a million"
    find(page.open_alert, ft.TextField, "Target (CHF; a share: %)").value = "500'000"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "Half a million saved."
    texts = [str(c.value) for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "Half a million" in texts
    context.show(view("Forecast"))

    press(find(context.body.content, ft.OutlinedButton, "Save as a scenario"))
    find(page.open_alert, ft.TextField, "Scenario name").value = "Lean"
    find(page.open_alert, ft.TextField, "Salary growth (% a year)").value = "0"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "Lean saved."
    saved = context.read(lambda r: r.saved_scenarios())
    assert saved[0][1] == "Lean" and saved[0][2].salary_growth == 0.0
