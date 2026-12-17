from datetime import date
from pathlib import Path

import pytest

from money_man.data.database import Database
from money_man.data.repository import Repository
from money_man.engine.cash_flow import summarize_periods
from money_man.models.account import AccountSide
from money_man.services.flows import compute_flows, refresh_estimated_flows

D1, D2 = date(2026, 10, 31), date(2026, 11, 30)


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        yield Repository(database)


def setup(repo: Repository):
    cash = repo.create_account("Cash", AccountSide.ASSET, "cash", "Checking Accounts")
    fund = repo.create_account("Fund", AccountSide.ASSET, "investment", "Investments")
    loan = repo.create_account("Loan", AccountSide.LIABILITY, "mortgage", "Mortgage Loan")
    repo.set_balance(D1, cash, 10_000_00)
    repo.set_balance(D1, fund, 40_000_00)
    repo.set_balance(D1, loan, 200_000_00)
    return cash, fund, loan


def by_account(flows):
    return {f.account_name: f for f in flows}


def test_transfer_leaves_estimated_saving_unchanged(repo: Repository) -> None:
    """Phase 2 exit criterion."""
    cash, fund, loan = setup(repo)
    # Saved 3'000 from salary; moved 2'000 to the fund and repaid 500 of the loan.
    repo.set_balance(D2, cash, 10_500_00)
    repo.set_balance(D2, fund, 42_000_00)
    repo.set_balance(D2, loan, 199_500_00)
    without_transfers = summarize_periods(compute_flows(repo))[0].external_flow_minor

    repo.add_transfer(date(2026, 11, 25), cash, fund, 2_000_00)
    repo.add_transfer(date(2026, 11, 28), cash, loan, 500_00)
    summary = summarize_periods(compute_flows(repo))[0]

    assert without_transfers == summary.external_flow_minor == 3_000_00
    assert summary.net_worth_change_minor == 3_000_00
    assert summary.transfer_total_minor == 0


def test_transfers_move_the_flow_to_the_right_account(repo: Repository) -> None:
    cash, fund, loan = setup(repo)
    repo.set_balance(D2, cash, 10_500_00)
    repo.set_balance(D2, fund, 42_000_00)
    repo.set_balance(D2, loan, 199_500_00)
    repo.add_transfer(date(2026, 11, 25), cash, fund, 2_000_00)
    repo.add_transfer(date(2026, 11, 28), cash, loan, 500_00)

    flows = by_account(compute_flows(repo))

    # Cash grew by 500 although 2'500 left it: 3'000 came in from outside (salary saved).
    assert (flows["Cash"].balance_change_minor, flows["Cash"].transfer_net_minor) == (
        500_00,
        -2_500_00,
    )
    assert flows["Cash"].external_flow_minor == 3_000_00
    # The fund's growth is fully explained by the transfer; the loan repayment too.
    assert flows["Fund"].external_flow_minor == 0
    assert flows["Loan"].balance_change_minor == 500_00  # liability down = net worth up
    assert flows["Loan"].external_flow_minor == 0


def test_market_dependent_accounts_have_low_confidence(repo: Repository) -> None:
    _, fund, _ = setup(repo)
    repo.set_balance(D2, fund, 41_000_00)  # market gain, no transfer

    flows = by_account(compute_flows(repo))
    summary = summarize_periods(compute_flows(repo))[0]

    assert flows["Fund"].confidence == "low"
    assert summary.low_confidence_minor == 1_000_00
    assert summary.medium_confidence_minor == 0


def test_transfer_on_the_opening_date_belongs_to_the_previous_period(repo: Repository) -> None:
    cash, fund, _ = setup(repo)
    repo.add_transfer(D1, cash, fund, 1_000_00)
    repo.set_balance(D2, cash, 10_000_00)

    assert compute_flows(repo) == []


def test_new_account_counts_from_zero(repo: Repository) -> None:
    setup(repo)
    pillar = repo.create_account("Pillar 3a", AccountSide.ASSET, "retirement", "Retirement")
    repo.set_balance(D2, pillar, 7_000_00)

    assert by_account(compute_flows(repo))["Pillar 3a"].external_flow_minor == 7_000_00


def test_flows_are_stored_and_review_flag_survives(repo: Repository) -> None:
    cash, _, _ = setup(repo)
    repo.set_balance(D2, cash, 11_000_00)
    refresh_estimated_flows(repo)
    repo.connection.execute("UPDATE estimated_flows SET reviewed = 1")
    repo.connection.commit()

    refresh_estimated_flows(repo)
    stored = repo.connection.execute(
        "SELECT external_flow_minor, reviewed FROM estimated_flows"
    ).fetchall()
    assert [tuple(r) for r in stored] == [(1_000_00, 1)]

    repo.set_balance(D2, cash, 12_000_00)  # changed: needs a new review
    refresh_estimated_flows(repo)
    stored = repo.connection.execute(
        "SELECT external_flow_minor, reviewed FROM estimated_flows"
    ).fetchall()
    assert [tuple(r) for r in stored] == [(2_000_00, 0)]
