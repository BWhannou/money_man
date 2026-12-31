"""The This month checklist: each step's status found from the data, and the ticks."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from money_man.checklist import (
    CHECK,
    DONE,
    SUGGESTED,
    TODO,
    WAITING,
    month_checklist,
    progress,
    set_tick,
)
from money_man.data.database import Database
from money_man.data.income_import import IncomeReceipt
from money_man.data.payslip_import import Payslip
from money_man.data.repository import Repository
from money_man.engine.fixed_costs import SPENDING
from money_man.models.account import AccountSide
from money_man.models.month import Month

MONTH = Month(2026, 12)
TODAY = date(2026, 12, 16)


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        repository = Repository(database)
        cash = repository.create_account("Cash", AccountSide.ASSET, "cash", "Checking")
        savings = repository.create_account("Savings", AccountSide.ASSET, "savings", "Checking")
        repository.set_balance(date(2026, 11, 30), cash, 20_000_00)
        repository.set_balance(date(2026, 11, 30), savings, 5_000_00)
        yield repository, {"cash": cash, "savings": savings}


def steps(repository: Repository, today: date = TODAY) -> dict:
    return {s.key: s for s in month_checklist(repository, MONTH, today)}


def test_steps_without_data_are_left_out(repo) -> None:
    repository, _ = repo
    found = steps(repository)
    for key in ("equity", "prices", "real_estate", "payslip", "scpi", "card"):
        assert key not in found
    assert found["transfers"].status == CHECK
    assert found["review"].status == CHECK


def test_balance_sheet_step_follows_the_carried_entries(repo) -> None:
    repository, ids = repo
    assert steps(repository)["balances"].status == TODO  # no snapshot this month

    repository.set_balance(date(2026, 12, 15), ids["cash"], 21_000_00)
    step = steps(repository)["balances"]
    assert step.status == TODO
    assert "Savings" in step.detail and "1 not updated" in step.detail

    repository.set_balance(date(2026, 12, 15), ids["savings"], 5_100_00)
    assert steps(repository)["balances"].status == DONE


def test_a_value_carried_within_the_month_counts_as_updated(repo) -> None:
    repository, ids = repo
    repository.set_balance(date(2026, 12, 14), ids["cash"], 21_000_00)
    repository.set_balance(date(2026, 12, 14), ids["savings"], 5_100_00)
    repository.set_balance(date(2026, 12, 15), ids["cash"], 21_500_00)  # savings carried
    assert steps(repository)["balances"].status == DONE


def _slip(month: str, pay_day: int) -> Payslip:
    return Payslip(
        date.fromisoformat(month + "-01"),
        date.fromisoformat(f"{month}-{pay_day:02d}"),
        gross_minor=10_000_00,
        social_minor=3_000_00,
        net_pay_minor=7_000_00,
    )


def test_payslip_waits_for_payday_then_is_due(repo) -> None:
    repository, _ = repo
    repository.commit_payslips([_slip("2026-11", 25)])
    assert steps(repository, date(2026, 12, 16))["payslip"].status == WAITING
    assert "2026-12-25" in steps(repository, date(2026, 12, 16))["payslip"].detail
    assert steps(repository, date(2026, 12, 27))["payslip"].status == TODO

    repository.commit_payslips([_slip("2026-12", 24)])
    assert steps(repository, date(2026, 12, 27))["payslip"].status == DONE


def _receipt(day: date) -> IncomeReceipt:
    return IncomeReceipt(
        f"r-{day}",
        "scpi_distribution",
        day,
        Decimal("300"),
        "EUR",
        280_00,
        Decimal("0.93"),
        "manual",
    )


def test_scpi_is_due_three_months_after_the_last(repo) -> None:
    repository, _ = repo
    repository.commit_income_receipts([_receipt(date(2026, 10, 20))])
    assert steps(repository)["scpi"].status == WAITING  # next in 2027-01

    repository.commit_income_receipts([_receipt(date(2026, 9, 1))])
    repository.connection.execute("DELETE FROM income_receipts WHERE receipt_date = '2026-10-20'")
    assert steps(repository)["scpi"].status == TODO  # 2026-09 + 3 = 2026-12

    repository.commit_income_receipts([_receipt(date(2026, 12, 10))])
    assert steps(repository)["scpi"].status == DONE


def test_a_tick_closes_a_step_and_can_be_undone(repo) -> None:
    repository, _ = repo
    set_tick(repository, MONTH, "transfers", True)
    step = steps(repository)["transfers"]
    assert step.status == DONE and step.ticked

    set_tick(repository, MONTH, "balances", True)  # also closes a step the app sees open
    assert steps(repository)["balances"].status == DONE
    # Ticks belong to their month.
    assert not month_checklist(repository, Month(2026, 11), TODAY)[0].ticked

    set_tick(repository, MONTH, "transfers", False)
    set_tick(repository, MONTH, "balances", False)
    assert steps(repository)["transfers"].status == CHECK
    assert repository.get_setting(f"checklist.{MONTH}") is None


def test_cash_step_asks_for_a_top_up_below_the_reserve(repo) -> None:
    repository, ids = repo
    repository.set_balance(date(2026, 12, 15), ids["cash"], 500_00)
    repository.add_fixed_cost("Rent", SPENDING, "Housing", 2_000_00, "monthly", Month(2026, 1))
    step = steps(repository)["cash"]
    assert step.status == SUGGESTED  # advice: it does not block the month
    assert step.detail.startswith("Top up") and " now:" in step.detail


def test_cash_step_points_to_the_transfer_to_investments(repo) -> None:
    repository, _ = repo
    repository.add_fixed_cost(
        "Rent", SPENDING, "Housing", 2_000_00, "monthly", Month(2026, 1), day_of_month=1
    )
    repository.commit_payslips([_slip("2026-11", 25)])
    step = steps(repository)["cash"]
    # 20'000 in cash against a reserve of about 2'000: money to move out.
    assert step.status in (SUGGESTED, WAITING)
    assert "to investments on" in step.detail


def test_a_suggestion_does_not_count_as_left(repo) -> None:
    repository, ids = repo
    repository.set_balance(date(2026, 12, 15), ids["cash"], 500_00)
    repository.add_fixed_cost("Rent", SPENDING, "Housing", 2_000_00, "monthly", Month(2026, 1))
    found = month_checklist(repository, MONTH, TODAY)
    assert any(s.status == SUGGESTED for s in found)
    done, total, left = progress(found)
    assert total == len(found) - 1  # the cash suggestion is not a task
    assert left == sum(1 for s in found if s.status in (TODO, CHECK))
    assert done == sum(1 for s in found if s.status == DONE)
