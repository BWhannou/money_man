"""Trips from the change of the Boursorama and Revolut balances: hand-calculated cases."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from money_man.checklist import DONE, TODO, month_checklist
from money_man.data.database import Database
from money_man.data.repository import Repository
from money_man.data.statement_import import INFLOW, OUTFLOW, Statement, StatementRow
from money_man.engine.loan import LoanTerms
from money_man.engine.real_estate import Loan
from money_man.models.account import AccountSide
from money_man.models.month import Month
from money_man.services.cash_flow import month_inputs
from money_man.services.trips import TripPeriod, missing_for, trip_periods

JUNE, JULY = Month(2026, 6), Month(2026, 7)


def test_the_formula() -> None:
    # Change +200 = sent 1'500 + SCPI 1'400 - (loan 900 + trips + back 300): trips 1'500.
    period = TripPeriod(
        date(2026, 5, 20), date(2026, 6, 19), 1500_00, 300_00, 1400_00, 900_00, 0, 200_00
    )
    assert period.trips_minor == 1500_00


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        ubs = repo.create_account("UBS current", AccountSide.ASSET, "cash", "X")
        card = repo.create_account("UBS card", AccountSide.LIABILITY, "credit_card", "X")
        repo.create_account("Revolut current", AccountSide.ASSET, "cash", "X")
        repo.create_account("Crowdfunding", AccountSide.ASSET, "real_estate", "X")
        debt = repo.create_account("Loan", AccountSide.LIABILITY, "loan", "X")
        # 1'200 over 12 months without interest or insurance: 100 on the first of each month.
        terms = LoanTerms(Decimal(1200), Decimal(0), 12, 0, date(2026, 1, 1), Decimal(0))
        repo.save_loan(Loan(debt, "CHF", terms))
        top_up = StatementRow(date(2026, 6, 5), 400_00, OUTFLOW, "Top-up Revolut", excluded=True)
        late = StatementRow(date(2026, 6, 25), 70_00, OUTFLOW, "Top-up Revolut", excluded=True)
        cards = Statement("card.csv", "ubs_card", [top_up, late])
        cards.covered = (date(2026, 5, 1), date(2026, 7, 25))
        repo.commit_statement(card, cards)
        back = StatementRow(
            date(2026, 6, 10), 50_00, INFLOW, "Back", counterparty="Revolut", excluded=True
        )
        account = Statement("account.csv", "ubs_account", [back])
        account.covered = (date(2026, 5, 1), date(2026, 7, 31))
        repo.commit_statement(ubs, account)
        yield repo, {a.name: a.id for a in repo.list_accounts()}


def test_a_month_is_the_balance_sheet_period_ending_in_it(repo) -> None:
    repository, ids = repo
    repository.set_balance(date(2026, 5, 20), ids["Revolut current"], 10_00)
    repository.set_balance(date(2026, 6, 19), ids["Revolut current"], 90_00)
    # 400 sent - 50 back - 100 loan - 80 more on the account = 170; the 25 June top-up is
    # after the balance sheet: July's.
    (period,) = trip_periods(repository, JUNE)
    assert (period.start, period.end) == (date(2026, 5, 20), date(2026, 6, 19))
    assert month_inputs(repository, JUNE).trips_minor == 170_00
    assert month_inputs(repository, JULY).trips_minor == 0  # no balance sheet in July yet
    assert missing_for(repository, JULY) == (
        "not computed: no balance sheet with Boursorama and Revolut updated in the month"
    )
    assert missing_for(repository, Month(2026, 4)) is None  # before the first statement
    # July: 70 sent - 100 loan + 60 left the account = 30.
    repository.set_balance(date(2026, 7, 20), ids["Revolut current"], 30_00)
    assert month_inputs(repository, JULY).trips_minor == 30_00
    # August: no statement reaches it, so nothing was sent or came back as far as the app
    # knows: 30 left the account - 100 loan = -70, shown with a warning.
    repository.set_balance(date(2026, 8, 20), ids["Revolut current"], 0)
    assert month_inputs(repository, Month(2026, 8)).trips_minor == -70_00
    assert missing_for(repository, Month(2026, 8)) == (
        "estimated without all the data: the UBS cash account statement stops on 2026-07-31 "
        "and the UBS card statement stops on 2026-07-25, before the balance sheet of 2026-08-20"
    )
    assert missing_for(repository, JULY) is None


def test_a_card_statement_too_old_warns_and_the_checklist_asks_for_it(repo) -> None:
    repository, ids = repo
    repository.set_balance(date(2026, 6, 19), ids["Revolut current"], 0)
    repository.set_balance(date(2026, 7, 28), ids["Revolut current"], 0)

    def steps() -> dict:
        return {s.key: s for s in month_checklist(repository, JULY, date(2026, 7, 30))}

    # The card stops on 25 July, the cash account on 31 July: only the card is late.
    assert len(trip_periods(repository, JULY)) == 1  # still estimated
    assert missing_for(repository, JULY) == (
        "estimated without all the data: the UBS card statement stops on 2026-07-25, before "
        "the balance sheet of 2026-07-28"
    )
    assert steps()["account"].status == DONE and steps()["card"].status == TODO
    assert "up to the balance sheet of 2026-07-28" in steps()["card"].detail
    more = Statement("card2.csv", "ubs_card", [])
    more.covered = (date(2026, 7, 26), date(2026, 7, 29))
    repository.commit_statement(ids["UBS card"], more)
    assert missing_for(repository, JULY) is None and steps()["card"].status == DONE
    # The cash account's files are listed on Transactions, not counted as covering its flows.
    formats = {b.source_format for b in repository.list_import_batches(cash_account=True)}
    assert formats == {"ubs_card", "ubs_account"}
    assert ids["UBS current"] not in repository.statement_coverage()


def test_money_from_an_investment_recorded_on_transfers_is_not_a_negative_trip(repo) -> None:
    repository, ids = repo
    repository.set_balance(date(2026, 5, 20), ids["Revolut current"], 0)
    repository.set_balance(date(2026, 6, 19), ids["Revolut current"], 1000_00)
    assert month_inputs(repository, JUNE).trips_minor == 250_00 - 1000_00
    repository.add_transfer(date(2026, 6, 15), ids["Crowdfunding"], ids["Revolut current"], 900_00)
    assert month_inputs(repository, JUNE).trips_minor == 150_00


def _statement(*rows: StatementRow) -> Statement:
    return Statement("card.csv", "swisscard", rows=list(rows))


def test_revolut_top_ups_are_set_aside_at_import(repo) -> None:
    repository = repo[0] if isinstance(repo, tuple) else repo
    accounts = {a.name: a.id for a in repository.list_accounts()}
    other = repository.create_account("Second card", AccountSide.LIABILITY, "credit_card", "X")
    day = date(2026, 9, 5)
    rows = (
        StatementRow(day, 80_00, OUTFLOW, "REVOLUT**0000*, PARIS"),
        StatementRow(day, 30_00, OUTFLOW, "Top-up", counterparty="Revolut**0000*"),
        StatementRow(day, 12_00, OUTFLOW, "Canteen"),
        StatementRow(day, 5_00, INFLOW, "Refund Revolut"),
    )
    before = sum(a for _, kind, a in repository.revolut_and_wise() if kind == "top_up")
    result = repository.commit_statement(other, _statement(*rows))
    assert (result.top_ups, result.ignored) == (2, 1)
    assert other in repository.top_up_cards()
    after = sum(a for _, kind, a in repository.revolut_and_wise() if kind == "top_up")
    assert after - before == 110_00
    kept = [t for t in repository.list_transactions(account_id=other) if not t.excluded]
    assert [t.description for t in kept] == ["Canteen"]
    # Counted again by hand, then the same file imported again: it stays as chosen.
    top_up = next(
        t for t in repository.list_transactions(account_id=other) if t.amount_minor == 80_00
    )
    repository.set_excluded(top_up.id, False)
    assert repository.commit_statement(other, _statement(*rows)).top_ups == 0
    # Not from a bank account: only a card pays into Revolut this way.
    row = StatementRow(day, 20_00, OUTFLOW, "Revolut")
    assert repository.commit_statement(accounts["UBS current"], _statement(row)).top_ups == 0


def test_without_a_revolut_account_the_payment_stays_spending(tmp_path: Path) -> None:
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repository = Repository(database)
        card = repository.create_account("Card", AccountSide.LIABILITY, "credit_card", "X")
        row = StatementRow(date(2026, 9, 5), 80_00, OUTFLOW, "REVOLUT**0000*, PARIS")
        assert repository.commit_statement(card, _statement(row)).top_ups == 0
        assert not repository.list_transactions()[0].excluded


def test_a_transfer_to_private_equity_is_invested_not_saved(tmp_path: Path) -> None:
    with Database(tmp_path / "pe.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        bank = repo.create_account("Bank", AccountSide.ASSET, "cash", "X")
        shares = repo.create_account("Unlisted", AccountSide.ASSET, "private_equity", "X")
        repo.add_transfer(date(2026, 12, 23), bank, shares, 1000_00)
        repo.add_transfer(date(2026, 12, 28), shares, bank, 300_00)
        repo.add_transfer(date(2026, 11, 23), bank, shares, 50_00)
        assert month_inputs(repo, Month(2026, 12)).net_buys_minor == 700_00
