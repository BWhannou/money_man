"""Storage access for the application.

All SQL lives here so that the SQLite implementation can be replaced by a Supabase one in
Stage 2 without touching the engine or the UI.
"""

import csv
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ..models.account import AccountSide
from ..models.money import amount_text
from ..models.month import month_text
from .database import Database
from .errors import RefusedChangeError
from .flow_store import FlowMixin
from .forecast_store import ForecastMixin
from .income_store import IncomeMixin
from .ledger import LedgerMixin
from .portfolio_store import PortfolioMixin
from .project_store import ProjectMixin
from .real_estate_store import RealEstateMixin
from .sub_account_store import SubAccountMixin
from .trip_store import TripMixin
from .workbook_import import ImportedAccount, WorkbookImport

# Stable IDs for imported records, so that a re-import updates the same rows.
_NAMESPACE = uuid.UUID("6f1d3c52-8a7e-4f4b-9a63-2a1f0f6f2d11")


def workbook_account_id(source_name: str) -> str:
    return str(uuid.uuid5(_NAMESPACE, f"workbook-account:{source_name}"))


def workbook_snapshot_id(snapshot_date: date) -> str:
    return str(uuid.uuid5(_NAMESPACE, f"workbook-snapshot:{snapshot_date.isoformat()}"))


@dataclass(frozen=True)
class EntryRow:
    snapshot_date: date
    account_id: str
    account_name: str
    side: AccountSide
    group_name: str
    sort_order: int
    amount_minor: int
    account_type: str = "other"
    source: str = "workbook"


@dataclass(frozen=True)
class AccountRecord:
    id: str
    name: str
    side: AccountSide
    account_type: str
    group_name: str
    sort_order: int
    active: bool
    institution: str | None
    source_name: str | None


@dataclass(frozen=True)
class SnapshotRecord:
    id: str
    snapshot_date: date
    source: str
    note: str | None


@dataclass(frozen=True)
class TransferRow:
    id: str
    transfer_date: date
    from_account_id: str
    to_account_id: str
    amount_minor: int
    note: str | None


@dataclass(frozen=True)
class StoredFlow:
    """An estimated flow as written to ``estimated_flows`` (see engine.cash_flow)."""

    account_id: str
    from_snapshot_id: str
    to_snapshot_id: str
    balance_change_minor: int
    transfer_net_minor: int
    valuation_change_minor: int
    external_flow_minor: int
    confidence: str
    exact_flow_minor: int | None = None


@dataclass(frozen=True)
class CommitResult:
    batch_id: str
    backup_path: str | None
    accounts_created: int
    accounts_updated: int
    snapshots_created: int
    snapshots_replaced: int
    snapshots_skipped: tuple[date, ...]
    entries_written: int


class ImportRefusedError(RuntimeError):
    """The staged import has errors and cannot be committed."""


# Entry sources: 'workbook' (imported), 'manual' (entered in the app), 'carried' (copied from
# the previous snapshot when a new one is created, i.e. not re-observed).
CARRIED = "carried"
MANUAL = "manual"


class Repository(
    LedgerMixin,
    PortfolioMixin,
    RealEstateMixin,
    IncomeMixin,
    ForecastMixin,
    FlowMixin,
    SubAccountMixin,
    ProjectMixin,
    TripMixin,
):
    def __init__(self, database: Database) -> None:
        self.database = database
        self.connection = database.connection

    # --- Reads ---------------------------------------------------------------------------

    def entry_rows(self) -> list[EntryRow]:
        rows = self.connection.execute(
            """
            SELECT s.snapshot_date, a.id, a.name, a.side, COALESCE(a.group_name, ''),
                   a.sort_order, e.amount_minor, a.account_type, e.source
            FROM balance_entries e
            JOIN balance_snapshots s ON s.id = e.snapshot_id
            JOIN accounts a ON a.id = e.account_id
            ORDER BY s.snapshot_date, a.sort_order, a.name
            """
        ).fetchall()
        return [
            EntryRow(
                snapshot_date=date.fromisoformat(row[0]),
                account_id=row[1],
                account_name=row[2],
                side=AccountSide(row[3]),
                group_name=row[4],
                sort_order=row[5],
                amount_minor=row[6],
                account_type=row[7],
                source=row[8],
            )
            for row in rows
        ]

    def account_count(self) -> int:
        return self.connection.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]

    # --- Workbook import -----------------------------------------------------------------

    def commit_workbook_import(self, staged: WorkbookImport) -> CommitResult:
        """Write a staged import in one transaction, after backing up a non-empty database.

        Accounts are matched on their workbook name. Snapshots previously imported from the
        workbook are replaced; a snapshot entered in the app on the same date is kept and the
        workbook one skipped.
        """
        if staged.errors:
            raise ImportRefusedError(
                f"{len(staged.errors)} error(s) in the import; nothing was written."
            )

        backup_path = None
        if self.account_count() > 0:
            backup_path = str(self.database.backup("pre-import"))

        conn = self.connection
        batch_id = str(uuid.uuid4())
        created = updated = snapshots_created = snapshots_replaced = entries = 0
        skipped: list[date] = []

        with conn:
            conn.execute(
                "INSERT INTO import_batches(id, source_file, source_kind, row_count, status) "
                "VALUES (?, ?, 'workbook', 0, 'committed')",
                (batch_id, staged.source_file),
            )

            account_ids: dict[str, str] = {}
            for account in staged.accounts:
                account_id, was_created = self._upsert_account(account)
                account_ids[account.source_name] = account_id
                created += was_created
                updated += not was_created

            for snapshot in staged.snapshots:
                day = snapshot.snapshot_date.isoformat()
                # One snapshot per month: the month's snapshot, whatever its day.
                existing = conn.execute(
                    "SELECT id, source FROM balance_snapshots "
                    "WHERE substr(snapshot_date, 1, 7) = ?",
                    (day[:7],),
                ).fetchone()
                if existing is not None and not existing[1].startswith("workbook"):
                    skipped.append(snapshot.snapshot_date)
                    continue
                if existing is not None:
                    snapshot_id = existing[0]
                    conn.execute(
                        "DELETE FROM balance_entries WHERE snapshot_id = ?", (snapshot_id,)
                    )
                    conn.execute(
                        "UPDATE balance_snapshots SET snapshot_date = ?, source = ?, "
                        "import_batch_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (day, snapshot.source, batch_id, snapshot_id),
                    )
                    snapshots_replaced += 1
                else:
                    snapshot_id = workbook_snapshot_id(snapshot.snapshot_date)
                    conn.execute(
                        "INSERT INTO balance_snapshots(id, snapshot_date, source, import_batch_id) "
                        "VALUES (?, ?, ?, ?)",
                        (snapshot_id, day, snapshot.source, batch_id),
                    )
                    snapshots_created += 1
                conn.executemany(
                    "INSERT INTO balance_entries(snapshot_id, account_id, amount_minor, source) "
                    "VALUES (?, ?, ?, 'workbook')",
                    [
                        (snapshot_id, account_ids[entry.source_name], entry.amount_minor)
                        for entry in snapshot.entries
                    ],
                )
                entries += len(snapshot.entries)

            conn.execute(
                "UPDATE import_batches SET row_count = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (entries, batch_id),
            )

        return CommitResult(
            batch_id=batch_id,
            backup_path=backup_path,
            accounts_created=created,
            accounts_updated=updated,
            snapshots_created=snapshots_created,
            snapshots_replaced=snapshots_replaced,
            snapshots_skipped=tuple(skipped),
            entries_written=entries,
        )

    def _upsert_account(self, account: ImportedAccount) -> tuple[str, bool]:
        conn = self.connection
        row = conn.execute(
            "SELECT id FROM accounts WHERE source_name = ?", (account.source_name,)
        ).fetchone()
        values = (
            account.side.value,
            account.account_type,
            account.group_name,
            account.sort_order,
            int(account.active),
        )
        if row is not None:
            # The display name is left alone so that a rename in the app survives re-imports.
            conn.execute(
                "UPDATE accounts SET side = ?, account_type = ?, group_name = ?, sort_order = ?, "
                "active = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (*values, row[0]),
            )
            return row[0], False
        account_id = workbook_account_id(account.source_name)
        conn.execute(
            "INSERT INTO accounts(id, name, side, account_type, group_name, sort_order, active, "
            "source_name, currency) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'CHF')",
            (account_id, account.source_name, *values, account.source_name),
        )
        return account_id, True

    # --- Accounts ------------------------------------------------------------------------

    def list_accounts(self, include_archived: bool = True) -> list[AccountRecord]:
        rows = self.connection.execute(
            "SELECT id, name, side, account_type, COALESCE(group_name, ''), sort_order, active, "
            "institution, source_name FROM accounts "
            + ("" if include_archived else "WHERE active = 1 ")
            + "ORDER BY side, sort_order, name"
        ).fetchall()
        return [
            AccountRecord(
                id=row[0],
                name=row[1],
                side=AccountSide(row[2]),
                account_type=row[3],
                group_name=row[4],
                sort_order=row[5],
                active=bool(row[6]),
                institution=row[7],
                source_name=row[8],
            )
            for row in rows
        ]

    def get_account(self, account_id: str) -> AccountRecord:
        for account in self.list_accounts():
            if account.id == account_id:
                return account
        raise RefusedChangeError(f"Unknown account {account_id!r}.")

    def create_account(
        self,
        name: str,
        side: AccountSide,
        account_type: str,
        group_name: str,
        institution: str | None = None,
    ) -> str:
        name = name.strip()
        if not name:
            raise RefusedChangeError("An account needs a name.")
        if any(a.name == name for a in self.list_accounts()):
            raise RefusedChangeError(f"An account named {name!r} already exists.")
        account_id = str(uuid.uuid4())
        with self.connection:
            next_order = self.connection.execute(
                "SELECT COALESCE(MAX(sort_order), 0) + 1 FROM accounts WHERE sort_order < 1000"
            ).fetchone()[0]
            self.connection.execute(
                "INSERT INTO accounts(id, name, side, account_type, group_name, sort_order, "
                "active, institution, currency, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 1, ?, 'CHF', CURRENT_TIMESTAMP)",
                (
                    account_id,
                    name,
                    side.value,
                    account_type,
                    group_name.strip() or "Other",
                    next_order,
                    institution,
                ),
            )
        return account_id

    def update_account(
        self,
        account_id: str,
        name: str,
        account_type: str,
        group_name: str,
        institution: str | None = None,
    ) -> None:
        """Rename or regroup an account. The side cannot change: it would rewrite history."""
        self.get_account(account_id)
        name = name.strip()
        if not name:
            raise RefusedChangeError("An account needs a name.")
        if any(a.name == name and a.id != account_id for a in self.list_accounts()):
            raise RefusedChangeError(f"An account named {name!r} already exists.")
        with self.connection:
            self.connection.execute(
                "UPDATE accounts SET name = ?, account_type = ?, group_name = ?, institution = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (name, account_type, group_name.strip() or "Other", institution, account_id),
            )

    def latest_balance_minor(self, account_id: str) -> int:
        row = self.connection.execute(
            "SELECT e.amount_minor FROM balance_entries e "
            "JOIN balance_snapshots s ON s.id = e.snapshot_id "
            "WHERE e.account_id = ? ORDER BY s.snapshot_date DESC LIMIT 1",
            (account_id,),
        ).fetchone()
        return row[0] if row else 0

    def archive_account(self, account_id: str) -> None:
        """Hide an account from new snapshots. Its history stays. Only a zero balance can go."""
        account = self.get_account(account_id)
        balance = self.latest_balance_minor(account_id)
        if balance != 0:
            raise RefusedChangeError(
                f"{account.name!r} still holds {amount_text(balance)} CHF. Set its balance to 0 "
                "(or record a transfer out) before archiving it."
            )
        with self.connection:
            self.connection.execute(
                "UPDATE accounts SET active = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (account_id,),
            )

    def unarchive_account(self, account_id: str) -> None:
        self.get_account(account_id)
        with self.connection:
            self.connection.execute(
                "UPDATE accounts SET active = 1, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (account_id,),
            )

    def delete_account(self, account_id: str) -> None:
        """Delete an account created by mistake. Refused once it has any history."""
        account = self.get_account(account_id)
        used = self.connection.execute(
            """
            SELECT (SELECT COUNT(*) FROM balance_entries WHERE account_id = :id)
                 + (SELECT COUNT(*) FROM transfers
                    WHERE from_account_id = :id OR to_account_id = :id)
                 + (SELECT COUNT(*) FROM transactions WHERE account_id = :id)
                 + (SELECT COUNT(*) FROM positions WHERE account_id = :id)
                 + (SELECT COUNT(*) FROM equity_plan_purchases WHERE account_id = :id)
            """,
            {"id": account_id},
        ).fetchone()[0]
        if used:
            raise RefusedChangeError(
                f"{account.name!r} has history and cannot be deleted; archive it instead."
            )
        with self.connection:
            self.connection.execute("DELETE FROM accounts WHERE id = ?", (account_id,))

    # --- Snapshots and balances ----------------------------------------------------------

    def list_snapshots(self) -> list[SnapshotRecord]:
        rows = self.connection.execute(
            "SELECT id, snapshot_date, source, note FROM balance_snapshots ORDER BY snapshot_date"
        ).fetchall()
        return [SnapshotRecord(r[0], date.fromisoformat(r[1]), r[2], r[3]) for r in rows]

    def month_snapshot_day(self, day: date) -> date:
        """The day of the month's update: the latest snapshot in ``day``'s month, else ``day``.

        Keeping all of a month's balances on one date keeps the net worth of that date whole.
        """
        row = self.connection.execute(
            "SELECT MAX(snapshot_date) FROM balance_snapshots "
            "WHERE substr(snapshot_date, 1, 7) = ?",
            (month_text(day),),
        ).fetchone()
        return date.fromisoformat(row[0]) if row and row[0] else day

    def ensure_snapshot(self, day: date) -> str:
        """Return the snapshot on ``day``, creating it if needed.

        One snapshot per month (schema 023): when the month already has one on another day,
        the database is backed up and that snapshot moves to ``day``, with its balances, so
        it replaces the old date. Otherwise a new snapshot starts as a copy of the latest
        earlier one, restricted to active accounts, with every entry marked 'carried' until
        it is updated. Net worth on the new date is therefore complete from the start.
        """
        existing = self.connection.execute(
            "SELECT id FROM balance_snapshots WHERE snapshot_date = ?", (day.isoformat(),)
        ).fetchone()
        if existing:
            return existing[0]
        same_month = self.connection.execute(
            "SELECT id, snapshot_date FROM balance_snapshots WHERE substr(snapshot_date, 1, 7) = ?",
            (month_text(day),),
        ).fetchone()
        if same_month:
            self.database.backup(f"pre-replace-snapshot-{same_month[1]}")
            old, new = same_month[1], day.isoformat()
            with self.connection:
                self.connection.execute(
                    "UPDATE balance_snapshots SET snapshot_date = ?, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (new, same_month[0]),
                )
                # The month's forecast run and the goal plans made from it follow the date.
                self.connection.execute("DELETE FROM forecast_runs WHERE snapshot_date = ?", (new,))
                self.connection.execute(
                    "UPDATE forecast_runs SET snapshot_date = ? WHERE snapshot_date = ?",
                    (new, old),
                )
                self.connection.execute(
                    "UPDATE goal_plans SET from_snapshot_date = ? WHERE from_snapshot_date = ?",
                    (new, old),
                )
            return same_month[0]
        snapshot_id = str(uuid.uuid4())
        with self.connection:
            self.connection.execute(
                "INSERT INTO balance_snapshots(id, snapshot_date, source, updated_at) "
                "VALUES (?, ?, 'manual', CURRENT_TIMESTAMP)",
                (snapshot_id, day.isoformat()),
            )
            previous = self.connection.execute(
                "SELECT id FROM balance_snapshots WHERE snapshot_date < ? "
                "ORDER BY snapshot_date DESC LIMIT 1",
                (day.isoformat(),),
            ).fetchone()
            if previous:
                self.connection.execute(
                    "INSERT INTO balance_entries(snapshot_id, account_id, amount_minor, source) "
                    "SELECT ?, e.account_id, e.amount_minor, ? FROM balance_entries e "
                    "JOIN accounts a ON a.id = e.account_id "
                    "WHERE e.snapshot_id = ? AND a.active = 1",
                    (snapshot_id, CARRIED, previous[0]),
                )
        return snapshot_id

    def set_balance(
        self, day: date, account_id: str, amount_minor: int, note: str | None = None
    ) -> None:
        """Record one account's observed balance on ``day`` (the quick update).

        Editing a snapshot that came from the workbook turns it into an app snapshot, so a
        later workbook re-import does not overwrite the edit.
        """
        account = self.get_account(account_id)
        if not account.active:
            raise RefusedChangeError(f"{account.name!r} is archived; restore it first.")
        snapshot_id = self.ensure_snapshot(day)
        with self.connection:
            self.connection.execute(
                "INSERT INTO balance_entries(snapshot_id, account_id, amount_minor, source, note) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(snapshot_id, account_id) DO UPDATE SET "
                "amount_minor = excluded.amount_minor, source = excluded.source, "
                "note = excluded.note",
                (snapshot_id, account_id, amount_minor, MANUAL, note),
            )
            self.connection.execute(
                "UPDATE balance_snapshots SET source = 'manual', updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (snapshot_id,),
            )

    def delete_snapshot(self, day: date) -> Path:
        """Delete a snapshot and its balances, after a backup. Returns the backup path."""
        row = self.connection.execute(
            "SELECT id FROM balance_snapshots WHERE snapshot_date = ?", (day.isoformat(),)
        ).fetchone()
        if row is None:
            raise RefusedChangeError(f"No snapshot on {day}.")
        backup = self.database.backup(f"pre-delete-snapshot-{day.isoformat()}")
        with self.connection:
            self.connection.execute("DELETE FROM balance_snapshots WHERE id = ?", (row[0],))
        return backup

    # --- Transfers -----------------------------------------------------------------------

    def list_transfers(self) -> list[TransferRow]:
        rows = self.connection.execute(
            "SELECT id, transfer_date, from_account_id, to_account_id, amount_minor, note "
            "FROM transfers ORDER BY transfer_date, created_at"
        ).fetchall()
        return [TransferRow(r[0], date.fromisoformat(r[1]), r[2], r[3], r[4], r[5]) for r in rows]

    def add_transfer(
        self,
        day: date,
        from_account_id: str,
        to_account_id: str,
        amount_minor: int,
        note: str | None = None,
    ) -> str:
        if from_account_id == to_account_id:
            raise RefusedChangeError("A transfer needs two different accounts.")
        if amount_minor <= 0:
            raise RefusedChangeError("A transfer amount must be positive.")
        self.get_account(from_account_id)
        self.get_account(to_account_id)
        transfer_id = str(uuid.uuid4())
        with self.connection:
            self.connection.execute(
                "INSERT INTO transfers(id, transfer_date, from_account_id, to_account_id, "
                "amount_minor, note, source) VALUES (?, ?, ?, ?, ?, ?, 'manual')",
                (transfer_id, day.isoformat(), from_account_id, to_account_id, amount_minor, note),
            )
        return transfer_id

    def delete_transfer(self, transfer_id: str) -> Path:
        if not self.connection.execute(
            "SELECT 1 FROM transfers WHERE id = ?", (transfer_id,)
        ).fetchone():
            raise RefusedChangeError("Unknown transfer.")
        backup = self.database.backup("pre-delete-transfer")
        with self.connection:
            self.connection.execute(
                "UPDATE transactions SET transfer_id = NULL WHERE transfer_id = ?", (transfer_id,)
            )
            self.connection.execute("DELETE FROM transfers WHERE id = ?", (transfer_id,))
        return backup

    # --- Estimated flows -----------------------------------------------------------------

    def replace_estimated_flows(self, flows: Iterable[StoredFlow]) -> int:
        """Store freshly computed flows. A flow the user reviewed stays reviewed if unchanged."""
        conn = self.connection
        reviewed = {
            (r[0], r[1], r[2], r[3])
            for r in conn.execute(
                "SELECT account_id, from_snapshot_id, to_snapshot_id, external_flow_minor "
                "FROM estimated_flows WHERE reviewed = 1"
            )
        }
        count = 0
        with conn:
            conn.execute("DELETE FROM estimated_flows")
            for flow in flows:
                key = (
                    flow.account_id,
                    flow.from_snapshot_id,
                    flow.to_snapshot_id,
                    flow.external_flow_minor,
                )
                conn.execute(
                    "INSERT INTO estimated_flows(id, account_id, from_snapshot_id, "
                    "to_snapshot_id, balance_change_minor, transfer_net_minor, "
                    "valuation_change_minor, external_flow_minor, confidence, reviewed, "
                    "flow_type, exact_flow_minor) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        str(uuid.uuid4()),
                        flow.account_id,
                        flow.from_snapshot_id,
                        flow.to_snapshot_id,
                        flow.balance_change_minor,
                        flow.transfer_net_minor,
                        flow.valuation_change_minor,
                        flow.external_flow_minor,
                        flow.confidence,
                        int(key in reviewed),
                        "estimated" if flow.exact_flow_minor is None else "reconciled",
                        flow.exact_flow_minor,
                    ),
                )
                count += 1
        return count

    # --- Export --------------------------------------------------------------------------

    def export_csv(self, folder: Path) -> list[Path]:
        """Write accounts, balances, transfers, and transactions as CSV (CHF, UTF-8)."""
        folder.mkdir(parents=True, exist_ok=True)
        stamp = date.today().isoformat()
        accounts = {a.id: a for a in self.list_accounts()}
        written = []

        path = folder / f"accounts-{stamp}.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["name", "side", "type", "group", "active", "institution"])
            for a in accounts.values():
                writer.writerow(
                    [
                        a.name,
                        a.side.value,
                        a.account_type,
                        a.group_name,
                        int(a.active),
                        a.institution or "",
                    ]
                )
        written.append(path)

        path = folder / f"balances-{stamp}.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["date", "account", "side", "group", "amount_chf", "source"])
            for row in self.entry_rows():
                writer.writerow(
                    [
                        row.snapshot_date.isoformat(),
                        row.account_name,
                        row.side.value,
                        row.group_name,
                        amount_text(row.amount_minor),
                        row.source,
                    ]
                )
        written.append(path)

        path = folder / f"transfers-{stamp}.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["date", "from", "to", "amount_chf", "note"])
            for t in self.list_transfers():
                writer.writerow(
                    [
                        t.transfer_date.isoformat(),
                        accounts[t.from_account_id].name,
                        accounts[t.to_account_id].name,
                        amount_text(t.amount_minor),
                        t.note or "",
                    ]
                )
        written.append(path)

        categories = {c.id: c.name for c in self.list_categories()}
        path = folder / f"transactions-{stamp}.csv"
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["date", "account", "amount_chf", "description", "category", "kind"])
            for t in reversed(self.list_transactions()):
                writer.writerow(
                    [
                        t.transaction_date.isoformat(),
                        accounts[t.account_id].name,
                        amount_text(t.signed_minor),
                        t.description,
                        categories.get(t.category_id or "", ""),
                        t.bucket,
                    ]
                )
        written.append(path)
        return written
