import sqlite3
from pathlib import Path

import pytest

from money_man.data.database import MIGRATIONS, Database
from money_man.models.money import to_minor

ALL_VERSIONS = [version for version, _ in MIGRATIONS]


def table_names(database: Database) -> set[str]:
    return {
        row[0]
        for row in database.connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }


def test_migration_creates_tables_once(tmp_path: Path) -> None:
    with Database(tmp_path / "money.sqlite3") as database:
        assert database.migrate() == ALL_VERSIONS
        assert database.migrate() == []
        tables = table_names(database)

    assert {
        "schema_migrations",
        "accounts",
        "balance_snapshots",
        "balance_entries",
        "transactions",
        "scenarios",
        "import_batches",
        "categories",
        "budgets",
        "transfers",
        "estimated_flows",
        "positions",
        "prices",
        "equity_plan_purchases",
        "equity_plan_awards",
        "goals",
    }.issubset(tables)


def test_database_folder_is_created(tmp_path: Path) -> None:
    path = tmp_path / "financial_database" / "money.sqlite3"

    with Database(path) as database:
        database.migrate()

    assert path.is_file()


def test_uses_rollback_journal_not_wal(tmp_path: Path) -> None:
    with Database(tmp_path / "money.sqlite3") as database:
        mode = database.connection.execute("PRAGMA journal_mode").fetchone()[0]

    assert mode == "delete"


def test_new_database_is_not_backed_up(tmp_path: Path) -> None:
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()

    assert not (tmp_path / "backups").exists()


def test_existing_database_is_backed_up_before_migration(tmp_path: Path) -> None:
    path = tmp_path / "money.sqlite3"
    with Database(path) as database:
        database.migrate(MIGRATIONS[:1])
        database.connection.execute(
            "INSERT INTO accounts(id, name, side, account_type) "
            "VALUES ('cash', 'Cash', 'asset', 'cash')"
        )
        database.connection.commit()

    with Database(path) as database:
        assert database.migrate() == ALL_VERSIONS[1:]

    backups = list((tmp_path / "backups").glob("money-*-pre-002_*.sqlite3"))
    assert len(backups) == 1
    copy = sqlite3.connect(str(backups[0]))
    try:
        assert copy.execute("SELECT id FROM accounts").fetchall() == [("cash",)]
        versions = [row[0] for row in copy.execute("SELECT version FROM schema_migrations")]
        assert versions == ALL_VERSIONS[:1]
    finally:
        copy.close()


def test_failed_migration_is_rolled_back(tmp_path: Path) -> None:
    broken = (
        "099_broken",
        "CREATE TABLE half_done (id TEXT); INSERT INTO missing_table VALUES (1);",
    )

    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        with pytest.raises(sqlite3.OperationalError):
            database.migrate([*MIGRATIONS, broken])

        assert "half_done" not in table_names(database)
        assert "099_broken" not in database.applied_versions()


def test_invalid_migration_version_is_rejected(tmp_path: Path) -> None:
    with Database(tmp_path / "money.sqlite3") as database:
        with pytest.raises(ValueError):
            database.migrate([("1'); DROP TABLE accounts; --", "SELECT 1;")])


def test_transaction_fingerprint_is_unique(tmp_path: Path) -> None:
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        conn = database.connection
        conn.execute(
            "INSERT INTO accounts(id, name, side, account_type) "
            "VALUES ('cash', 'Cash', 'asset', 'cash')"
        )
        insert = (
            "INSERT INTO transactions(id, account_id, transaction_date, amount_minor, "
            "direction, fingerprint) VALUES (?, 'cash', '2026-12-14', 1000, 'outflow', 'fp')"
        )
        conn.execute(insert, ("tx-1",))

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(insert, ("tx-2",))


def test_transfer_to_same_account_is_rejected(loaded_database: Database) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        loaded_database.connection.execute(
            "INSERT INTO transfers(id, transfer_date, from_account_id, to_account_id, "
            "amount_minor) VALUES ('bad', '2026-12-02', 'brokerage', 'brokerage', 100)"
        )


def test_transfer_to_unknown_account_is_rejected(loaded_database: Database) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        loaded_database.connection.execute(
            "INSERT INTO transfers(id, transfer_date, from_account_id, to_account_id, "
            "amount_minor) VALUES ('bad', '2026-12-02', 'brokerage', 'nowhere', 100)"
        )


def test_estimated_flow_must_add_up(loaded_database: Database) -> None:
    insert = (
        "INSERT INTO estimated_flows(id, account_id, from_snapshot_id, to_snapshot_id, "
        "balance_change_minor, transfer_net_minor, valuation_change_minor, "
        "external_flow_minor) VALUES (?, 'cash-checking', '2026-11-14', '2026-12-14', ?, ?, ?, ?)"
    )
    conn = loaded_database.connection
    conn.execute(insert, ("ok", 250000, -250000, 0, 500000))

    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(insert, ("bad", 250000, -250000, 0, 250000))


def test_fixture_net_worth_from_database(loaded_database: Database, fixture_data) -> None:
    rows = loaded_database.connection.execute(
        """
        SELECT s.snapshot_date,
               SUM(CASE a.side WHEN 'asset' THEN e.amount_minor ELSE -e.amount_minor END)
        FROM balance_entries e
        JOIN balance_snapshots s ON s.id = e.snapshot_id
        JOIN accounts a ON a.id = e.account_id
        GROUP BY s.snapshot_date
        """
    ).fetchall()
    expected_net_worth = fixture_data["expected"]["net_worth"]
    expected = {day: to_minor(value) for day, value in expected_net_worth.items()}

    assert dict(rows) == expected
