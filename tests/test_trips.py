"""Revolut statements (every currency in CHF) and trips: hand-calculated cases, fake data."""

from datetime import date
from pathlib import Path

import pytest

from money_man.checklist import DONE, TODO, month_checklist
from money_man.data.database import Database
from money_man.data.errors import RefusedChangeError
from money_man.data.repository import Repository
from money_man.data.revolut_import import same_person
from money_man.data.statement_import import (
    INFLOW,
    OUTFLOW,
    Statement,
    StatementRow,
    UnknownStatementError,
    read_revolut,
)
from money_man.engine.card_categories import merchant_category
from money_man.models.account import AccountSide
from money_man.models.month import Month
from money_man.services.cash_flow import cash_flow_view, month_inputs
from money_man.services.revolut import not_covered, preview

HEAD = "Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance"
MAY, JUNE = Month(2026, 5), Month(2026, 6)


def _row(kind: str, day: str, text: str, amount: str, currency: str, balance: str, fee="0.00"):
    at = f"2026-{day}"
    return f"{kind},Current,{at},{at},{text},{amount},{fee},{currency},COMPLETED,{balance}"


CHF = [
    _row("Topup", "05-20 08:00:00", "Top-up by *0000", "1000.00", "CHF", "1000.00"),
    _row("Exchange", "05-20 09:00:00", "Exchanged to EUR", "-450.00", "CHF", "550.00"),
    _row("Card Payment", "05-25 10:00:00", "motorhire.com", "-100.00", "CHF", "450.00"),
    _row("ATM", "05-26 10:00:00", "Cash withdrawal at Coop", "-50.00", "CHF", "400.00"),
    _row("Transfer", "06-05 10:00:00", "Transfer to Bob Sample", "-20.00", "CHF", "380.00"),
    _row("Transfer", "06-06 10:00:00", "SWIFT Transfer to Ann Sample", "-80.00", "CHF", "299", "1"),
]
EUR = [
    _row("Exchange", "05-20 09:00:00", "Exchanged to EUR", "500.00", "EUR", "500.00"),
    _row("Exchange", "06-01 09:00:00", "Exchanged to KES", "-100.00", "EUR", "400.00"),
    _row("Card Payment", "06-02 10:00:00", "Bistro", "-10.00", "EUR", "390.00"),
    _row("Card Payment", "06-20 10:00:00", "Urban Rider", "-200.00", "EUR", "190.00"),
    _row("Topup", "06-21 10:00:00", "Payment from JANE ANN SAMPLE", "10.00", "EUR", "200.00"),
]
KES = [
    _row("Exchange", "06-01 09:00:00", "Exchanged to KES", "15000.00", "KES", "15000.00"),
    _row("ATM", "06-03 10:00:00", "Cash withdrawal at Bank", "-10000.00", "KES", "4900", "100.00"),
]
NAME = "Jane Ann Sample"


def _files(folder: Path, **currencies: list[str]) -> list[Path]:
    paths = []
    for name, rows in currencies.items():
        path = folder / f"account-statement_2026-05-01_2026-06-30_{name}.csv"
        path.write_text("\n".join([HEAD, *rows]), encoding="utf-8")
        paths.append(path)
    return paths


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repository = Repository(database)
        repository.setup_default_categories()
        repository.create_account("Revolut current", AccountSide.ASSET, "cash", "X")
        repository.create_account("Card", AccountSide.LIABILITY, "credit_card", "X")
        yield repository


def _accounts(repo: Repository) -> dict[str, str]:
    return {a.name: a.id for a in repo.list_accounts()}


def _import(repo: Repository, paths: list[Path], name: str | None = NAME):
    return repo.commit_statement(_accounts(repo)["Revolut current"], read_revolut(paths, name))


def _line(repo: Repository, text: str):
    return next(t for t in repo.list_transactions() if text in t.description)


def _category(repo: Repository, text: str) -> str | None:
    names = {c.id: c.name for c in repo.list_categories()}
    return names.get(_line(repo, text).category_id or "")


def test_every_currency_is_converted_at_the_users_own_rates(tmp_path: Path) -> None:
    statement = read_revolut(_files(tmp_path, chf=CHF, eur=EUR, kes=KES), NAME)
    rows = {r.description: (r.signed_minor, r.excluded, r.original) for r in statement.rows}
    # 450 CHF for 500 EUR: 0.90. 100 EUR for 15'000 KES: 90 CHF, 0.006 a shilling.
    assert rows["Bistro"] == (-9_00, False, "EUR 10.00")
    assert rows["Cash withdrawal at Bank"] == (-60_00, False, "KES 10000.00")
    assert rows["Fee: Cash withdrawal at Bank"] == (-60, False, "KES 100.00")
    assert rows["motorhire.com"] == (-100_00, False, None)
    # Own money: the top-up, the transfer to and the payment from the user's name.
    own = {text for text, (_, aside, _) in rows.items() if aside}
    assert own == {
        "Top-up by *0000",
        "SWIFT Transfer to Ann Sample",
        "Payment from JANE ANN SAMPLE",
    }
    assert not any(text.startswith("Exchanged") for text in rows)
    # 299 + 200 EUR x 0.90 + 4'900 KES x 0.006.
    assert statement.balance_minor == 299_00 + 180_00 + 29_40
    assert statement.currencies == ("CHF", "EUR", "KES")
    assert statement.period == (date(2026, 5, 1), date(2026, 6, 30))  # from the files' names
    assert not statement.issues


def test_a_missing_currency_is_reported(tmp_path: Path) -> None:
    statement = read_revolut(_files(tmp_path, chf=CHF, eur=EUR), NAME)
    (issue,) = statement.issues
    assert issue.severity == "warning" and "Exchanged to KES (EUR -100.00)" in issue.message
    alone = read_revolut(_files(tmp_path, kes=KES), NAME)
    assert not alone.rows and any("no rate" in i.message for i in alone.issues)
    other = tmp_path / "other.csv"
    other.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(UnknownStatementError):
        read_revolut([other])


def test_a_shared_surname_is_someone_else() -> None:
    assert same_person("Ann Sample", NAME) and same_person("SAMPLE JANE ANN", NAME)
    assert not same_person("Bob Sample", NAME) and not same_person("Sample", NAME)


def test_the_users_name_is_guessed(tmp_path: Path) -> None:
    statement = read_revolut(_files(tmp_path, chf=CHF, eur=EUR, kes=KES))
    assert statement.own_name == NAME  # twice, the others once


def test_importing_again_adds_nothing_even_at_another_rate(repo, tmp_path: Path) -> None:
    paths = _files(tmp_path, chf=CHF, eur=EUR, kes=KES)
    first = _import(repo, paths)
    assert first.inserted == 11 and repo.own_name() == NAME
    # A later export has an exchange nearer to the payments: other CHF amounts, same rows.
    at = "06-20 09:00:00"
    chf = [*CHF, _row("Exchange", at, "Exchanged to EUR", "-190.00", "CHF", "109.00")]
    eur = [*EUR, _row("Exchange", at, "Exchanged to EUR", "200.00", "EUR", "400.00")]
    again = _import(repo, _files(tmp_path, chf=chf, eur=eur, kes=KES))
    assert (again.inserted, again.duplicates) == (0, 11)
    # Two files that overlap, picked together, count once.
    more = tmp_path / "b"
    more.mkdir()
    both = read_revolut([*paths, *_files(more, eur=EUR)], NAME)
    assert len(both.rows) == 11


def test_lines_are_sorted_and_cash_is_spending(repo, tmp_path: Path) -> None:
    _import(repo, _files(tmp_path, chf=CHF, eur=EUR, kes=KES))
    assert _category(repo, "Urban Rider") == "Moto and car"  # by the merchant's name
    assert _category(repo, "withdrawal at Coop") == "Cash"  # not the shop's category
    assert _category(repo, "motorhire") is None and _category(repo, "Bob") is None
    # June: Bistro 9, cash 60 + 0.60, Urban Rider 180, Bob 20, the transfer's fee 1.
    assert sum(a for _, a in month_inputs(repo, JUNE).spending) == 270_60
    assert merchant_category("Uber") == "Transport" and merchant_category("Someone") is None


def test_dates_make_a_trip_and_the_hand_has_the_last_word(repo, tmp_path: Path) -> None:
    _import(repo, _files(tmp_path, chf=CHF, eur=EUR, kes=KES))
    trip = repo.add_trip("Lakes", date(2026, 6, 1), date(2026, 6, 14))
    total = repo.trip_totals()[trip]
    assert (total.during_minor, total.by_hand_minor, total.cash_minor) == (69_60, 0, 60_60)
    assert _category(repo, "Bistro") == "Travel"
    assert _line(repo, "Bob").trip_id is None  # money to people is not sorted by the dates
    # Paid before leaving: linked by hand, in its own month, without a rule for the merchant.
    repo.set_trip(_line(repo, "motorhire").id, trip)
    assert repo.trip_totals()[trip].total_minor == 169_60
    assert dict(month_inputs(repo, MAY).spending)["Travel"] == 100_00
    assert not [r for r in repo.list_rules() if "motorhire" in r.pattern]
    # Not part of the trip after all; the next change of dates leaves it alone.
    repo.set_trip(_line(repo, "Bistro").id, None)
    repo.update_trip(trip, "Lakes", date(2026, 5, 30), date(2026, 6, 14))
    assert _line(repo, "Bistro").trip_id is None
    # Another category takes a line off its trip.
    leisure = repo.expense_category("Leisure and hobbies")
    repo.set_category(_line(repo, "motorhire").id, leisure)
    assert repo.trip_totals()[trip].by_hand_minor == 0
    # Shorter dates, then no trip: the lines go back to their usual category.
    repo.update_trip(trip, "Lakes", date(2026, 6, 10), date(2026, 6, 14))
    assert _category(repo, "withdrawal at Bank") == "Cash"
    repo.delete_trip(trip)
    assert repo.list_trips() == []


def test_a_card_payment_can_join_a_trip_but_not_by_its_date(repo) -> None:
    card = _accounts(repo)["Card"]
    trip = repo.add_trip("Lakes", date(2026, 6, 1), date(2026, 6, 14))
    row = StatementRow(date(2026, 6, 3), 40_00, OUTFLOW, "Phone")
    repo.commit_statement(card, Statement("c.csv", "swisscard", [row]))
    assert repo.sort_trips() == 0 and _line(repo, "Phone").trip_id is None
    repo.set_trip(_line(repo, "Phone").id, trip)
    assert repo.trip_totals()[trip].by_hand_minor == 40_00


def test_trips_are_checked(repo) -> None:
    repo.add_trip("Lakes", date(2026, 6, 1), date(2026, 6, 14))
    for name, start, end in (
        ("", date(2026, 7, 1), date(2026, 7, 2)),
        ("Back", date(2026, 7, 2), date(2026, 7, 1)),
        ("Overlap", date(2026, 6, 14), date(2026, 6, 20)),
    ):
        with pytest.raises(RefusedChangeError):
            repo.add_trip(name, start, end)


def test_a_file_imported_after_the_trip_and_its_preview(repo, tmp_path: Path) -> None:
    repo.add_trip("Lakes", date(2026, 6, 1), date(2026, 6, 14))
    paths = _files(tmp_path, chf=CHF, eur=EUR, kes=KES)
    p = preview(repo, read_revolut(paths, NAME))
    assert [(t.name, t.spent_minor, t.cash_minor) for t in p.trips] == [("Lakes", 69_60, 60_60)]
    assert dict(p.categories) == {"Moto and car": 180_00, "Cash": 50_00, "Other": 1_00}
    assert (p.to_sort_minor, p.people_out_minor, p.people_in_minor) == (100_00, 20_00, 0)
    assert p.own_count == 3
    assert _import(repo, paths).on_trips == 3


def test_money_sent_to_revolut_without_a_statement_is_said(repo, tmp_path: Path) -> None:
    card = _accounts(repo)["Card"]
    rows = [
        StatementRow(date(2026, 6, 5), 80_00, OUTFLOW, "REVOLUT**0000*, PARIS"),
        StatementRow(date(2026, 7, 5), 30_00, OUTFLOW, "Top-up", counterparty="Revolut**0000*"),
        StatementRow(date(2026, 7, 6), 12_00, OUTFLOW, "Canteen"),
        StatementRow(date(2026, 7, 7), 5_00, INFLOW, "Refund Revolut"),
    ]
    statement = Statement("card.csv", "swisscard", rows)
    result = repo.commit_statement(card, statement)
    assert (result.top_ups, result.ignored) == (2, 1)
    months = [Month(2026, m) for m in range(1, 9)]
    assert not_covered(repo, months) == {JUNE: 80_00, Month(2026, 7): 30_00}

    def step():
        steps = month_checklist(repo, Month(2026, 7), date(2026, 7, 8))
        return next(s for s in steps if s.key == "revolut")

    assert step().status == TODO and "None imported yet" in step().detail
    _import(repo, _files(tmp_path, chf=CHF, eur=EUR, kes=KES))
    assert step().status == DONE
    assert cash_flow_view(repo, Month(2026, 7)).revolut_missing == ((Month(2026, 7), 30_00),)
    # Counted again by hand, then the same file imported again: it stays as chosen.
    top_up = _line(repo, "REVOLUT**")
    repo.set_excluded(top_up.id, False)
    assert repo.commit_statement(card, statement).top_ups == 0


def test_without_a_revolut_account_the_payment_stays_spending(tmp_path: Path) -> None:
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repository = Repository(database)
        card = repository.create_account("Card", AccountSide.LIABILITY, "credit_card", "X")
        row = StatementRow(date(2026, 9, 5), 80_00, OUTFLOW, "REVOLUT**0000*, PARIS")
        statement = Statement("card.csv", "swisscard", [row])
        assert repository.commit_statement(card, statement).top_ups == 0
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
