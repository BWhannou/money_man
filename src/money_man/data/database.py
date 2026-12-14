"""SQLite database initialization and migrations."""

import sqlite3
from collections.abc import Iterable
from pathlib import Path
from typing import Union

MIGRATIONS: tuple[tuple[str, str], ...] = (
    (
        "001_initial_schema",
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE accounts (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            side TEXT NOT NULL CHECK (side IN ('asset', 'liability')),
            account_type TEXT NOT NULL,
            currency TEXT NOT NULL DEFAULT 'CHF',
            active INTEGER NOT NULL DEFAULT 1,
            institution TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE balance_snapshots (
            id TEXT PRIMARY KEY,
            snapshot_date TEXT NOT NULL UNIQUE,
            source TEXT NOT NULL DEFAULT 'manual',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE balance_entries (
            snapshot_id TEXT NOT NULL,
            account_id TEXT NOT NULL,
            amount_minor INTEGER NOT NULL,
            source TEXT NOT NULL DEFAULT 'manual',
            PRIMARY KEY (snapshot_id, account_id),
            FOREIGN KEY (snapshot_id) REFERENCES balance_snapshots(id) ON DELETE CASCADE,
            FOREIGN KEY (account_id) REFERENCES accounts(id)
        );

        CREATE TABLE transactions (
            id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL,
            transaction_date TEXT NOT NULL,
            amount_minor INTEGER NOT NULL,
            direction TEXT NOT NULL CHECK (direction IN ('inflow', 'outflow')),
            category TEXT,
            description TEXT,
            fingerprint TEXT UNIQUE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (account_id) REFERENCES accounts(id)
        );

        CREATE TABLE scenarios (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            assumptions TEXT NOT NULL,
            seed INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );

        CREATE INDEX idx_balance_entries_account
            ON balance_entries(account_id);
        CREATE INDEX idx_transactions_account_date
            ON transactions(account_id, transaction_date);
        """,
    ),
)


class Database:
    def __init__(self, path: Union[str, Path]) -> None:
        self.path = str(path)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        self.connection.close()

    def migrate(self, migrations: Iterable[tuple[str, str]] = MIGRATIONS) -> list[str]:
        applied = self._applied_versions()
        newly_applied: list[str] = []

        for version, sql in migrations:
            if version in applied:
                continue
            with self.connection:
                self.connection.executescript(sql)
                self.connection.execute(
                    "INSERT INTO schema_migrations(version) VALUES (?)",
                    (version,),
                )
            newly_applied.append(version)

        return newly_applied

    def _applied_versions(self) -> set[str]:
        tables = {
            row[0]
            for row in self.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if "schema_migrations" not in tables:
            return set()
        return {
            row[0]
            for row in self.connection.execute(
                "SELECT version FROM schema_migrations"
            )
        }
