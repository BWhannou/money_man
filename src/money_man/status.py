"""Headless summary of the database, shown by the app's start screen."""

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .data.database import Database
from .models.money import from_minor


@dataclass(frozen=True)
class DatabaseStatus:
    path: Path
    schema_versions: tuple[str, ...]
    account_count: int
    snapshot_count: int
    latest_snapshot_date: str | None
    latest_net_worth: Decimal | None


def database_status(database: Database) -> DatabaseStatus:
    conn = database.connection
    account_count = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    snapshot_count = conn.execute("SELECT COUNT(*) FROM balance_snapshots").fetchone()[0]
    latest = conn.execute(
        """
        SELECT s.snapshot_date,
               SUM(CASE a.side WHEN 'asset' THEN e.amount_minor ELSE -e.amount_minor END)
        FROM balance_snapshots s
        JOIN balance_entries e ON e.snapshot_id = s.id
        JOIN accounts a ON a.id = e.account_id
        GROUP BY s.id
        ORDER BY s.snapshot_date DESC
        LIMIT 1
        """
    ).fetchone()
    return DatabaseStatus(
        path=database.path,
        schema_versions=tuple(sorted(database.applied_versions())),
        account_count=account_count,
        snapshot_count=snapshot_count,
        latest_snapshot_date=latest[0] if latest else None,
        latest_net_worth=from_minor(latest[1]) if latest else None,
    )


def format_chf(amount: Decimal) -> str:
    """Swiss formatting: apostrophe thousands separator, two decimals."""
    return f"CHF {amount:,.2f}".replace(",", "'")
