from datetime import date
from pathlib import Path

import pytest
import synthetic_workbook as synthetic

from money_man.data.database import Database
from money_man.data.repository import ImportRefusedError, Repository
from money_man.data.workbook_import import parse_sheets


def staged(current_as_of=None, data=None):
    return parse_sheets(data or synthetic.sheets(), "synthetic.xlsx", current_as_of)


@pytest.fixture
def repository(tmp_path: Path):
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        yield Repository(database)


def test_first_import_creates_everything_without_backup(repository: Repository) -> None:
    result = repository.commit_workbook_import(staged())

    assert result.accounts_created == 9
    assert result.snapshots_created == 2
    assert result.entries_written == 10
    assert result.backup_path is None
    batch = repository.connection.execute(
        "SELECT source_kind, status, row_count FROM import_batches"
    ).fetchone()
    assert tuple(batch) == ("workbook", "committed", 10)


def test_reimport_is_idempotent_and_backed_up(repository: Repository) -> None:
    repository.commit_workbook_import(staged())
    before = repository.entry_rows()

    result = repository.commit_workbook_import(staged())

    assert result.accounts_created == 0
    assert result.accounts_updated == 9
    assert result.snapshots_created == 0
    assert result.snapshots_replaced == 2
    assert result.backup_path is not None and Path(result.backup_path).is_file()
    assert repository.entry_rows() == before


def test_rename_in_app_survives_reimport(repository: Repository) -> None:
    repository.commit_workbook_import(staged())
    repository.connection.execute(
        "UPDATE accounts SET name = 'My savings' WHERE source_name = 'Test savings'"
    )
    repository.connection.commit()

    repository.commit_workbook_import(staged())

    names = {row.account_name for row in repository.entry_rows()}
    assert "My savings" in names and "Test savings" not in names


def test_snapshot_entered_in_app_is_not_overwritten(repository: Repository) -> None:
    conn = repository.connection
    conn.execute(
        "INSERT INTO balance_snapshots(id, snapshot_date, source) "
        "VALUES ('manual', '2026-02-15', 'manual')"
    )
    conn.commit()

    result = repository.commit_workbook_import(staged())

    assert result.snapshots_skipped == (date(2026, 2, 15),)
    assert result.snapshots_created == 1


def test_import_with_errors_is_refused(repository: Repository) -> None:
    data = synthetic.sheets()
    data["Graphs"][3][3] = -1.0

    with pytest.raises(ImportRefusedError):
        repository.commit_workbook_import(staged(data=data))

    assert repository.account_count() == 0


def test_entry_rows_carry_account_presentation(repository: Repository) -> None:
    repository.commit_workbook_import(staged(current_as_of=date(2026, 3, 1)))

    rows = [r for r in repository.entry_rows() if r.snapshot_date == date(2026, 3, 1)]

    assert [r.account_name for r in rows][:3] == [
        "Test current account",
        "Test second account",
        "Test savings",
    ]
    assert {r.group_name for r in rows} >= {"Checking Accounts", "Mortgage Loan"}
