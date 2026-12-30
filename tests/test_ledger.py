"""Transactions, categories, budgets, and transfer links in the database (Phase 3 exit
criteria: no duplicates on re-import; months reconcile; transfers are not income or
spending)."""

from datetime import date
from pathlib import Path

import pytest
from test_budget_engine import budget_rows

from money_man.data.budget_import import parse_budget_sheet
from money_man.data.database import Database
from money_man.data.ledger import DESCRIPTION, SOURCE_CATEGORY
from money_man.data.repository import RefusedChangeError, Repository
from money_man.data.statement_import import INFLOW, OUTFLOW, Statement, StatementRow
from money_man.models.account import AccountSide
from money_man.services.flows import compute_flows, month_summary, refresh_estimated_flows


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        yield Repository(database)


@pytest.fixture
def ids(repo: Repository) -> dict[str, str]:
    return {
        "cash": repo.create_account("Cash", AccountSide.ASSET, "cash", "Checking"),
        "card": repo.create_account("Card", AccountSide.LIABILITY, "credit_card", "Cards"),
        "fund": repo.create_account("Fund", AccountSide.ASSET, "investment", "Investments"),
    }


def row(day: int, signed: int, text: str, **kw) -> StatementRow:
    return StatementRow(
        transaction_date=date(2026, 3, day),
        amount_minor=abs(signed),
        direction=INFLOW if signed > 0 else OUTFLOW,
        description=text,
        **kw,
    )


def statement(*rows: StatementRow, name: str = "card.csv") -> Statement:
    return Statement(name, "swisscard", list(rows))


def test_reimport_creates_no_duplicates_but_keeps_identical_rows(repo, ids) -> None:
    coffee = row(2, -4_50, "COFFEE BAR")
    first = repo.commit_statement(ids["card"], statement(coffee, coffee, row(3, -20_00, "SHOP")))
    overlapping = statement(coffee, coffee, row(3, -20_00, "SHOP"), row(9, -7_00, "BAKERY"))
    second = repo.commit_statement(ids["card"], overlapping)

    assert (first.inserted, first.duplicates) == (3, 0)
    assert (second.inserted, second.duplicates) == (1, 3)
    assert len(repo.list_transactions()) == 4
    assert second.backup_path is not None


def test_errors_block_the_import(repo, ids) -> None:
    staged = statement(row(1, -1_00, "X"))
    staged.add("error", "Line 3: bad.")
    with pytest.raises(RefusedChangeError):
        repo.commit_statement(ids["card"], staged)
    assert repo.list_transactions() == []


def test_rules_categorize_on_import_and_when_remembered(repo, ids) -> None:
    food = repo.create_category("Food", "expense")
    fun = repo.create_category("Fun", "expense")
    repo.add_rule(SOURCE_CATEGORY, "GROCERY STORES", food)

    result = repo.commit_statement(
        ids["card"],
        statement(
            row(1, -30_00, "MARKET 1", source_category="Grocery Stores"),
            row(2, -12_00, "CINEMA CITY", counterparty="Cinema City"),
            row(9, -14_00, "CINEMA CITY", counterparty="Cinema City"),
        ),
    )
    assert result.categorized == 1

    cinema = next(t for t in repo.list_transactions() if t.transaction_date.day == 2)
    similar = repo.set_category(cinema.id, fun, remember=DESCRIPTION)

    assert similar == 1
    assert {t.description: t.category_id for t in repo.list_transactions()} == {
        "MARKET 1": food,
        "CINEMA CITY": fun,
    }
    assert [r.pattern for r in repo.list_rules()] == ["cinema city", "grocery stores"]


def test_card_repayment_marked_as_transfer_links_both_legs(repo, ids) -> None:
    salary = repo.create_category("Salary", "income")
    repo.commit_statement(ids["card"], statement(row(5, 800_00, "YOUR PAYMENT - THANK YOU")))
    repo.commit_statement(
        ids["cash"],
        statement(row(1, 5000_00, "EMPLOYER SA"), row(4, -800_00, "CARD BILL"), name="cash.csv"),
    )
    employer = next(t for t in repo.list_transactions() if t.description == "EMPLOYER SA")
    repo.set_category(employer.id, salary)
    before = month_summary(repo, "2026-03")
    assert before.income_minor == 5000_00  # the card credit is ignored by default

    payment = next(t for t in repo.list_transactions() if t.account_id == ids["card"])
    transfer_id = repo.mark_as_transfer(payment.id, ids["cash"])

    transfers = repo.list_transfers()
    assert [(t.from_account_id, t.to_account_id, t.amount_minor) for t in transfers] == [
        (ids["cash"], ids["card"], 800_00)
    ]
    linked = [t for t in repo.list_transactions() if t.transfer_id == transfer_id]
    assert {t.account_id for t in linked} == {ids["cash"], ids["card"]}

    after = month_summary(repo, "2026-03")
    assert after.income_minor == 5000_00 and after.expense_minor == 0
    assert after.transfer_net_minor == 0  # both legs cancel
    with pytest.raises(RefusedChangeError):
        repo.set_category(payment.id, salary)


def test_import_links_an_existing_transfer(repo, ids) -> None:
    repo.add_transfer(date(2026, 3, 10), ids["cash"], ids["fund"], 1000_00)
    result = repo.commit_statement(
        ids["cash"], statement(row(12, -1000_00, "TO BROKER"), row(12, -1000_00, "AGAIN"))
    )
    assert result.linked == 1  # one transfer, one leg per account
    summary = month_summary(repo, "2026-03")
    assert summary.invested_minor == 1000_00
    assert summary.expense_minor == 1000_00  # the second, unmatched one


def test_marking_a_transfer_leaves_estimated_saving_unchanged(repo, ids) -> None:
    repo.set_balance(date(2026, 2, 28), ids["cash"], 3000_00)
    repo.set_balance(date(2026, 2, 28), ids["card"], 500_00)
    repo.set_balance(date(2026, 3, 31), ids["cash"], 2400_00)
    repo.set_balance(date(2026, 3, 31), ids["card"], 0)
    saving = sum(f.external_flow_minor for f in compute_flows(repo))

    # The statement's first and last rows span the whole period, so it counts as covered.
    repo.commit_statement(
        ids["card"],
        statement(row(1, -60_00, "SHOP"), row(15, 500_00, "PAYMENT"), row(31, 60_00, "REFUND")),
    )
    payment = next(t for t in repo.list_transactions() if t.description == "PAYMENT")
    repo.mark_as_transfer(payment.id, ids["cash"])
    flows = compute_flows(repo)

    assert sum(f.external_flow_minor for f in flows) == saving == -100_00
    card = next(f for f in flows if f.account_id == ids["card"])
    assert card.exact_flow_minor == 0  # purchase and refund; the payment is a transfer leg
    refresh_estimated_flows(repo)
    stored = repo.connection.execute(
        "SELECT flow_type, exact_flow_minor FROM estimated_flows WHERE account_id = ?",
        (ids["card"],),
    ).fetchall()
    assert [tuple(r) for r in stored] == [("reconciled", 0)]


def test_exclude_unlink_and_undo_import(repo, ids) -> None:
    result = repo.commit_statement(ids["cash"], statement(row(3, 50_00, "Exchanged to CHF")))
    t = repo.list_transactions()[0]
    repo.set_excluded(t.id, True)
    assert month_summary(repo, "2026-03").income_minor == 0

    repo.mark_as_transfer(t.id, ids["fund"])
    with pytest.raises(RefusedChangeError):
        repo.set_excluded(t.id, True)
    repo.unlink_transfer(t.id)
    assert repo.list_transactions()[0].transfer_id is None
    assert len(repo.list_transfers()) == 1  # the transfer itself stays

    backup = repo.delete_import_batch(result.batch_id)
    assert backup.exists()
    assert repo.list_transactions() == [] and repo.list_import_batches() == []


def test_categories_and_budgets(repo, ids) -> None:
    food = repo.create_category("Food", "expense")
    with pytest.raises(RefusedChangeError):
        repo.create_category("food", "expense")
    with pytest.raises(RefusedChangeError):
        repo.set_budget(food, "2026-13", 1_00)
    repo.set_budget(food, "2026-01", 400_00)
    repo.set_budget(food, "2026-03", 450_00)
    repo.commit_statement(ids["card"], statement(row(4, -20_00, "MARKET")))
    t = repo.list_transactions()[0]
    repo.set_category(t.id, food)

    line = month_summary(repo, "2026-03").lines[0]
    assert (line.name, line.budget_minor, line.actual_minor) == ("Food", 450_00, 20_00)
    assert month_summary(repo, "2026-02").lines[0].budget_minor == 400_00

    repo.delete_category(food)
    assert repo.list_transactions()[0].category_id is None
    assert repo.list_budgets() == []


def test_budget_import_commit(repo, ids) -> None:
    repo.create_category("rent", "expense")  # existing, matched by name
    repo.commit_statement(
        ids["card"], statement(row(1, -9_00, "MARKET", source_category="Grocery Stores"))
    )
    staged = parse_budget_sheet(budget_rows())

    result = repo.commit_budget_import(staged, "2026-03")

    assert (result.categories_created, result.budgets_set, result.rules_added) == (4, 5, 1)
    assert result.categorized == 1
    summary = month_summary(repo, "2026-03")
    assert summary.budget_income_minor == 6250_50
    assert summary.budget_expense_minor == 2500_00
    assert Path(result.backup_path).exists()


def test_card_credits_are_ignored_by_default(repo, ids) -> None:
    salary = repo.create_category("Salary", "income")
    food = repo.create_category("Food", "expense")
    repo.add_rule(DESCRIPTION, "cashback", salary)
    repo.add_rule(DESCRIPTION, "market refund", food)
    repo.add_transfer(date(2026, 3, 20), ids["cash"], ids["card"], 300_00)
    result = repo.commit_statement(
        ids["card"],
        statement(
            row(2, -90_00, "MARKET"),
            row(5, 800_00, "YOUR PAYMENT - THANK YOU"),
            row(6, 5_00, "CASHBACK"),
            row(7, 20_00, "MARKET REFUND"),
            row(20, 300_00, "PAYMENT"),
        ),
    )
    assert (result.linked, result.ignored) == (1, 2)
    excluded = {t.description for t in repo.list_transactions() if t.excluded}
    assert excluded == {"YOUR PAYMENT - THANK YOU", "CASHBACK"}
    summary = month_summary(repo, "2026-03")
    assert summary.income_minor == 0
    assert summary.expense_minor == 70_00  # the refund still lowers spending

    # A bank account's credits are untouched, and the choice can be undone.
    cash = repo.commit_statement(ids["cash"], statement(row(1, 50_00, "GIFT"), name="cash.csv"))
    assert cash.ignored == 0
    payment = next(t for t in repo.list_transactions() if t.description == "CASHBACK")
    repo.set_excluded(payment.id, False)
    assert month_summary(repo, "2026-03").income_minor == 5_00 + 50_00


def test_migration_ignores_card_credits_already_imported(tmp_path: Path) -> None:
    from money_man.data.database import MIGRATIONS

    before_013 = [m for m in MIGRATIONS if m[0] < "013"]

    with Database(tmp_path / "old.sqlite3") as database:
        database.migrate(before_013)
        repo = Repository(database)
        card = repo.create_account("Card", AccountSide.LIABILITY, "credit_card", "Cards")
        cash = repo.create_account("Cash", AccountSide.ASSET, "cash", "Checking")
        for account, amount, direction, text in (  # the tables of then: not the app's own code
            (card, 800_00, "inflow", "PAYMENT"),
            (card, 10_00, "outflow", "SHOP"),
            (cash, 50_00, "inflow", "GIFT"),
        ):
            repo.connection.execute(
                "INSERT INTO transactions(id, account_id, transaction_date, amount_minor, "
                "direction, description) VALUES (?, ?, '2026-03-05', ?, ?, ?)",
                (text, account, amount, direction, text),
            )
        repo.connection.commit()
        assert database.migrate()[0] == "013_ignore_card_credits"
        assert {t.description for t in repo.list_transactions() if t.excluded} == {"PAYMENT"}


def test_default_category_by_merchant_type() -> None:
    from money_man.engine.card_categories import default_category

    assert default_category("EATING PLACES, RESTAURANTS") == "Restaurants and bars"
    assert default_category("SPORTING GOODS STORES") == "Leisure and hobbies"
    assert default_category("MOTOR VEHICLE SUPPLIES AND NEW PARTS") == "Moto and car"
    assert default_category("DEPARTMENT STORES") == "Shopping"
    assert default_category("MONEY TRANSFER--MERCHANT") == "Other"
    assert default_category(None) is None and default_category(" ") is None


def test_default_categories_sort_the_card(repo, ids) -> None:
    repo.commit_statement(
        ids["card"],
        statement(
            row(2, -40_00, "PIZZERIA", source_category="EATING PLACES, RESTAURANTS"),
            row(3, -90_00, "BIG STORE", source_category="DEPARTMENT STORES"),
            row(4, 10_00, "BIG STORE REFUND", source_category="DEPARTMENT STORES"),
            row(5, 500_00, "YOUR PAYMENT", source_category="Payment"),
        ),
    )
    assert month_summary(repo, "2026-03").expense_minor == 130_00  # refund ignored so far

    created, rules, categorized, backup = repo.setup_default_categories()
    assert (created, rules, categorized) == (11, 2, 3) and backup.is_file()
    by_text = {t.description: (t.category_id, t.excluded) for t in repo.list_transactions()}
    names = {c.id: c.name for c in repo.list_categories()}
    assert names[by_text["PIZZERIA"][0]] == "Restaurants and bars"
    assert names[by_text["BIG STORE REFUND"][0]] == "Shopping"  # counts again, as a refund
    assert by_text["YOUR PAYMENT"] == (None, True)  # a repayment stays ignored
    assert month_summary(repo, "2026-03").expense_minor == 120_00

    # A later statement: a new merchant type is learned at import.
    result = repo.commit_statement(
        ids["card"],
        statement(row(9, -15_00, "TRAIN", source_category="PASSENGER RAILWAYS"), name="b.csv"),
    )
    assert result.categorized == 1
    train = next(t for t in repo.list_transactions() if t.description == "TRAIN")
    assert names[train.category_id] == "Transport"
    assert repo.setup_default_categories()[:3] == (0, 0, 0)  # running it again changes nothing
