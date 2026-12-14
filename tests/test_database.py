import sqlite3

from money_man.data.database import Database


def test_migration_creates_tables_once(tmp_path) -> None:
    database_path = tmp_path / "money.db"

    with Database(database_path) as database:
        assert database.migrate() == ["001_initial_schema"]
        assert database.migrate() == []

        tables = {
            row[0]
            for row in database.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }

    assert {
        "schema_migrations",
        "accounts",
        "balance_snapshots",
        "balance_entries",
        "transactions",
        "scenarios",
    }.issubset(tables)


def test_transaction_fingerprint_is_unique(tmp_path) -> None:
    with Database(tmp_path / "money.db") as database:
        database.migrate()
        database.connection.execute(
            "INSERT INTO accounts(id, name, side, account_type) "
            "VALUES ('cash', 'Cash', 'asset', 'cash')"
        )
        values = (
            "tx-1",
            "cash",
            "2026-12-14",
            1000,
            "outflow",
            "fixture",
            "Fixture",
            "fingerprint",
        )
        database.connection.execute(
            "INSERT INTO transactions("
            "id, account_id, transaction_date, amount_minor, direction, "
            "category, description, fingerprint"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            values,
        )
        database.connection.commit()

        try:
            database.connection.execute(
                "INSERT INTO transactions("
                "id, account_id, transaction_date, amount_minor, direction, "
                "category, description, fingerprint"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ("tx-2", "cash", "2026-12-14", 1000, "outflow", None, None, "fingerprint"),
            )
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError("duplicate transaction fingerprint was accepted")
