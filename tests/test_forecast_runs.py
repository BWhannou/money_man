"""Forecast runs: the baseline forecast kept per monthly update, frozen once a newer balance
sheet exists (docs/goals.md, "Trusting the forecast")."""

from datetime import date
from pathlib import Path

import pytest

from money_man.data.database import Database
from money_man.data.repository import Repository
from money_man.engine.fixed_costs import SPENDING
from money_man.engine.forecast import AccountState, Assumptions, ForecastInputs
from money_man.engine.forecast_runs import RUN_MONTHS, ForecastRun, make_run
from money_man.models.account import AccountSide
from money_man.models.month import Month
from money_man.services.forecast import record_forecast_run

TODAY = date(2026, 12, 16)


def test_run_months_explain_the_net_worth() -> None:
    inputs = ForecastInputs(
        date(2026, 12, 15),
        [
            AccountState("cash", "Cash", True, "flat", None, 5000_00),
            AccountState("fund", "Fund", True, "equities", 0.06, 10000_00),
        ],
        "cash",
        salary_minor=6000_00,
    )
    base = Assumptions(allocation={"fund": 1.0}, horizon_years=10)
    run = make_run(inputs, base, TODAY)
    assert len(run.months) == RUN_MONTHS and run.months[0].month == "2027-01"
    assert run.assumptions.horizon_years == 2  # 24 months, whatever the screen's horizon
    previous = run.opening_net_worth_minor
    for m in run.months:
        assert m.net_worth_minor - previous == m.saved_minor + m.valuation_minor
        previous = m.net_worth_minor
    assert run.months[0].income_minor == 6000_00 and run.months[0].valuation_minor > 0
    stored = ForecastRun.from_stored(
        run.snapshot_date, run.made_on, run.assumptions.to_json(), run.months_json()
    )
    assert stored == run


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        repository = Repository(database)
        cash = repository.create_account("Cash", AccountSide.ASSET, "cash", "Checking")
        repository.set_balance(date(2026, 11, 30), cash, 20_000_00)
        yield repository, cash


def test_a_run_per_balance_sheet_frozen_once_a_newer_one_exists(repo) -> None:
    repository, cash = repo
    assert record_forecast_run(repository, TODAY) == date(2026, 11, 30)
    november = repository.forecast_runs()[0]

    # Same balance sheet, changed again: its run is remade.
    repository.set_balance(date(2026, 11, 30), cash, 21_000_00)
    record_forecast_run(repository, TODAY)
    runs = repository.forecast_runs()
    assert len(runs) == 1 and runs[0].opening_net_worth_minor == 21_000_00
    assert runs[0].months != november.months
    november = runs[0]

    # December's update: a second run; November's stays as made, even when the inputs change.
    repository.set_balance(date(2026, 12, 15), cash, 22_000_00)
    repository.add_fixed_cost("Rent", SPENDING, "Housing", 2_000_00, "monthly", Month(2026, 1))
    assert record_forecast_run(repository, TODAY) == date(2026, 12, 15)
    runs = repository.forecast_runs()
    assert [r.snapshot_date for r in runs] == [date(2026, 11, 30), date(2026, 12, 15)]
    assert runs[0] == november  # frozen: the rent added later is not in it
    assert runs[1].months[0].spending_minor == 2_000_00


def test_a_single_balance_edit_only_refreshes_an_existing_run(repo) -> None:
    repository, cash = repo
    assert record_forecast_run(repository, TODAY, only_existing=True) is None
    assert repository.forecast_runs() == []

    record_forecast_run(repository, TODAY)
    repository.set_balance(date(2026, 11, 30), cash, 25_000_00)
    assert record_forecast_run(repository, TODAY, only_existing=True) == date(2026, 11, 30)
    assert repository.forecast_runs()[0].opening_net_worth_minor == 25_000_00

    # A balance on a new date between monthly updates starts no run.
    repository.set_balance(date(2026, 12, 3), cash, 24_000_00)
    assert record_forecast_run(repository, TODAY, only_existing=True) is None
    assert [r.snapshot_date for r in repository.forecast_runs()] == [date(2026, 11, 30)]
