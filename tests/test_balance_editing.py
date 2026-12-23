import sqlite3
from datetime import date
from pathlib import Path

import pytest

from money_man.data.database import Database, DatabaseIntegrityError
from money_man.data.repository import CARRIED, MANUAL, RefusedChangeError, Repository
from money_man.models.account import AccountSide

D1, D2, D3 = date(2026, 10, 31), date(2026, 11, 30), date(2026, 12, 31)


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        yield Repository(database)


def accounts(repo: Repository) -> tuple[str, str, str]:
    cash = repo.create_account("Cash", AccountSide.ASSET, "cash", "Checking Accounts")
    fund = repo.create_account("Fund", AccountSide.ASSET, "investment", "Investment Accounts")
    loan = repo.create_account("Loan", AccountSide.LIABILITY, "mortgage", "Mortgage Loan")
    return cash, fund, loan


def balances(repo: Repository, day: date) -> dict[str, tuple[int, str]]:
    return {
        r.account_name: (r.amount_minor, r.source)
        for r in repo.entry_rows()
        if r.snapshot_date == day
    }


def test_quick_update_carries_other_accounts_forward(repo: Repository) -> None:
    cash, fund, loan = accounts(repo)
    repo.set_balance(D1, cash, 1000_00)
    repo.set_balance(D1, fund, 5000_00)
    repo.set_balance(D1, loan, 2000_00)

    repo.set_balance(D2, cash, 1500_00)

    assert balances(repo, D2) == {
        "Cash": (1500_00, MANUAL),
        "Fund": (5000_00, CARRIED),
        "Loan": (2000_00, CARRIED),
    }


def test_updating_same_day_overwrites(repo: Repository) -> None:
    cash, _, _ = accounts(repo)
    repo.set_balance(D1, cash, 100_00)
    repo.set_balance(D1, cash, 120_00)

    assert balances(repo, D1)["Cash"] == (120_00, MANUAL)
    assert len(repo.list_snapshots()) == 1


def test_editing_a_workbook_snapshot_protects_it_from_reimport(repo: Repository) -> None:
    cash, _, _ = accounts(repo)
    repo.connection.execute(
        "INSERT INTO balance_snapshots(id, snapshot_date, source) "
        "VALUES ('wb', '2026-10-31', 'workbook-history')"
    )
    repo.connection.commit()

    repo.set_balance(D1, cash, 10_00)

    assert repo.list_snapshots()[0].source == "manual"


def test_archived_account_is_not_carried_forward(repo: Repository) -> None:
    cash, fund, _ = accounts(repo)
    repo.set_balance(D1, cash, 100_00)
    repo.set_balance(D1, fund, 0)
    repo.archive_account(fund)

    repo.set_balance(D2, cash, 200_00)

    assert "Fund" not in balances(repo, D2)


def test_archive_requires_zero_balance(repo: Repository) -> None:
    cash, _, _ = accounts(repo)
    repo.set_balance(D1, cash, 100_00)

    with pytest.raises(RefusedChangeError, match="still holds"):
        repo.archive_account(cash)


def test_archived_account_cannot_be_updated_until_restored(repo: Repository) -> None:
    cash, _, _ = accounts(repo)
    repo.archive_account(cash)

    with pytest.raises(RefusedChangeError, match="archived"):
        repo.set_balance(D1, cash, 1)
    repo.unarchive_account(cash)
    repo.set_balance(D1, cash, 1)


def test_account_with_history_cannot_be_deleted(repo: Repository) -> None:
    cash, fund, _ = accounts(repo)
    repo.set_balance(D1, cash, 100_00)

    with pytest.raises(RefusedChangeError, match="archive it instead"):
        repo.delete_account(cash)
    repo.delete_account(fund)  # never used: allowed
    assert [a.name for a in repo.list_accounts()] == ["Cash", "Loan"]


def test_account_names_are_unique(repo: Repository) -> None:
    accounts(repo)

    with pytest.raises(RefusedChangeError, match="already exists"):
        repo.create_account("Cash", AccountSide.ASSET, "cash", "Checking Accounts")


def test_update_account_keeps_side(repo: Repository) -> None:
    cash, _, _ = accounts(repo)

    repo.update_account(cash, "Main cash", "cash", "Checking Accounts", "UBS")

    account = repo.get_account(cash)
    assert (account.name, account.side, account.institution) == (
        "Main cash",
        AccountSide.ASSET,
        "UBS",
    )


def test_delete_snapshot_is_backed_up(repo: Repository) -> None:
    cash, _, _ = accounts(repo)
    repo.set_balance(D1, cash, 100_00)

    backup = repo.delete_snapshot(D1)

    assert backup.is_file()
    assert repo.list_snapshots() == []


def test_transfers_validate_and_delete_with_backup(repo: Repository) -> None:
    cash, fund, _ = accounts(repo)
    with pytest.raises(RefusedChangeError):
        repo.add_transfer(D2, cash, cash, 100)
    with pytest.raises(RefusedChangeError):
        repo.add_transfer(D2, cash, fund, 0)

    transfer_id = repo.add_transfer(D2, cash, fund, 2000_00, "monthly")

    assert [t.amount_minor for t in repo.list_transfers()] == [2000_00]
    assert repo.delete_transfer(transfer_id).is_file()
    assert repo.list_transfers() == []


def test_export_csv(repo: Repository, tmp_path: Path) -> None:
    cash, fund, _ = accounts(repo)
    repo.set_balance(D1, cash, 1234_50)
    repo.add_transfer(D1, cash, fund, 100_00)

    files = repo.export_csv(tmp_path / "exports")

    assert [f.name.split("-")[0] for f in files] == [
        "accounts",
        "balances",
        "transfers",
        "transactions",
    ]
    balances_csv = files[1].read_text(encoding="utf-8")
    assert "2026-10-31,Cash,asset,Checking Accounts,1234.50,manual" in balances_csv


def test_restore_brings_back_the_balance_sheet(tmp_path: Path) -> None:
    path = tmp_path / "money.sqlite3"
    with Database(path) as database:
        database.migrate()
        repo = Repository(database)
        cash, _, _ = accounts(repo)
        repo.set_balance(D1, cash, 1000_00)
        saved = database.backup("before-mistake")
        repo.set_balance(D1, cash, 1_00)
        repo.set_balance(D2, cash, 2_00)

        undo = database.restore(saved)

        assert undo.is_file()
        assert [(r.snapshot_date, r.amount_minor) for r in repo.entry_rows()] == [(D1, 1000_00)]

    with Database(path) as reopened:
        assert len(Repository(reopened).entry_rows()) == 1


def test_restore_refuses_a_corrupt_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.sqlite3"
    bad.write_bytes(b"not a database")
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        with pytest.raises((sqlite3.DatabaseError, DatabaseIntegrityError)):
            database.restore(bad)
        assert database.list_backups() == []


def runs(repo: Repository) -> list[str]:
    return [r[0] for r in repo.connection.execute("SELECT snapshot_date FROM forecast_runs")]


def test_one_snapshot_per_month_the_new_day_replaces_the_old(repo: Repository) -> None:
    cash, fund, _ = accounts(repo)
    repo.set_balance(D1, cash, 1000_00)
    repo.set_balance(D2, cash, 1100_00)  # 2026-11-30
    repo.set_balance(D2, fund, 5000_00)
    repo.connection.execute(
        "INSERT INTO forecast_runs(id, snapshot_date, made_on, assumptions, months) "
        "VALUES ('run', '2026-11-30', '2026-11-30', '{}', '[]')"
    )
    repo.connection.commit()
    before = len(repo.database.list_backups())

    later = date(2026, 11, 2)  # an earlier or later day of the same month: the month's day
    repo.set_balance(later, fund, 5200_00)

    assert [s.snapshot_date for s in repo.list_snapshots()] == [D1, later]
    assert balances(repo, later) == {"Cash": (1100_00, MANUAL), "Fund": (5200_00, MANUAL)}
    assert len(repo.database.list_backups()) == before + 1  # backed up before the move
    assert runs(repo) == [later.isoformat()]
    with pytest.raises(sqlite3.IntegrityError):  # the schema refuses a second one
        repo.connection.execute(
            "INSERT INTO balance_snapshots(id, snapshot_date) VALUES ('x', '2026-11-15')"
        )


def test_migration_keeps_the_latest_snapshot_of_a_month(tmp_path: Path) -> None:
    from money_man.data.database import MIGRATIONS

    with Database(tmp_path / "old.sqlite3") as database:
        database.migrate([m for m in MIGRATIONS if m[0] < "023"])
        repo = Repository(database)
        cash, fund, loan = accounts(repo)
        repo.set_balance(D1, cash, 900_00)
        repo.set_balance(date(2026, 12, 15), cash, 1000_00)  # typed on the 15th
        repo.set_balance(date(2026, 12, 15), fund, 5000_00)
        # The 16th as the app made it before schema 023: a copy of the 15th, all carried,
        # then the loan typed; the fund's carried amount went stale (the 15th's typed one wins).
        repo.connection.execute(
            "INSERT INTO balance_snapshots(id, snapshot_date) VALUES ('s16', '2026-12-16')"
        )
        repo.connection.execute(
            "INSERT INTO balance_entries(snapshot_id, account_id, amount_minor, source) "
            "SELECT 's16', account_id, amount_minor, 'carried' FROM balance_entries "
            "WHERE snapshot_id = (SELECT id FROM balance_snapshots WHERE snapshot_date = ?)",
            ("2026-12-15",),
        )
        repo.connection.execute(
            "UPDATE balance_entries SET amount_minor = 999 "
            "WHERE snapshot_id = 's16' AND account_id = ?",
            (fund,),
        )
        repo.connection.execute(
            "INSERT INTO balance_entries(snapshot_id, account_id, amount_minor, source) "
            "VALUES ('s16', ?, 200000, 'manual')",
            (loan,),
        )
        for day in ("2026-12-15", "2026-12-16"):
            repo.connection.execute(
                "INSERT INTO forecast_runs(id, snapshot_date, made_on, assumptions, months) "
                "VALUES (?, ?, ?, '{}', '[]')",
                (day, day, day),
            )
        repo.connection.commit()

        assert database.migrate()[0] == "023_one_snapshot_per_month"
        assert [s.snapshot_date for s in repo.list_snapshots()] == [D1, date(2026, 12, 16)]
        assert balances(repo, date(2026, 12, 16)) == {
            "Cash": (1000_00, MANUAL),
            "Fund": (5000_00, MANUAL),
            "Loan": (2000_00, MANUAL),
        }
        assert runs(repo) == ["2026-12-16"]
