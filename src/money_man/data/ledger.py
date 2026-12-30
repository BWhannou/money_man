"""Storage for transactions, categories, budgets, and category rules (ROADMAP.md Phase 3).

``Repository`` inherits these methods; they are kept apart only to keep files readable.
Amounts are positive centimes with a direction: inflow (money into the account, net worth up)
or outflow. That holds for liabilities too: a card purchase is an outflow of the card account.
"""

import hashlib
import sqlite3
import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from ..engine.budget import RuleSpec, TransactionRow, match_category
from ..engine.card_categories import (
    CASH_WITHDRAWAL,
    CATEGORY_NAMES,
    default_category,
    merchant_category,
)
from ..models.month import Month
from .budget_import import BudgetImport
from .database import Database
from .errors import RefusedChangeError
from .statement_import import INFLOW, OUTFLOW, WISE, Statement, StatementRow

# An imported transaction is matched to a transfer of the same amount and account up to this
# many days apart (bank booking dates lag).
TRANSFER_MATCH_DAYS = 4
DESCRIPTION = "description"
SOURCE_CATEGORY = "source_category"
WISE_REFERENCES_KEY = "trips.wise_references"
OWN_NAME_KEY = "revolut.own_name"  # tells the user's own transfers from other people's
# A card payment into Revolut (transactions ``t``).
_TO_REVOLUT = (
    "(lower(coalesce(t.description, '')) LIKE '%revolut%' "
    "OR lower(coalesce(t.counterparty, '')) LIKE '%revolut%')"
)


@dataclass(frozen=True)
class CategoryRecord:
    id: str
    name: str
    kind: str  # income or expense


@dataclass(frozen=True)
class BudgetRecord:
    category_id: str
    month: str  # YYYY-MM; applies from this month until a later row for the same category
    amount_minor: int


@dataclass(frozen=True)
class RuleRecord:
    id: str
    match_field: str
    pattern: str
    category_id: str


@dataclass(frozen=True)
class BatchRecord:
    id: str
    account_id: str | None
    source_file: str
    source_format: str | None
    period_start: date | None
    period_end: date | None
    row_count: int
    imported_at: str


@dataclass(frozen=True)
class StatementResult:
    batch_id: str
    backup_path: str | None
    inserted: int
    duplicates: int
    categorized: int
    linked: int
    ignored: int = 0  # money into a credit card, marked as neither income nor expense
    top_ups: int = 0  # card payments into Revolut, set aside: a transfer
    on_trips: int = 0  # Revolut lines linked to a trip by their date


@dataclass(frozen=True)
class BudgetResult:
    backup_path: str
    categories_created: int
    budgets_set: int
    rules_added: int
    categorized: int


def fingerprint(account_id: str, row: StatementRow, occurrence: int) -> str:
    """Identity of an imported row. ``occurrence`` numbers identical rows within one file
    (two equal coffees on the same day), so an overlapping re-import skips both and keeps
    both. A row with its own ``identity`` (Revolut) is known by it alone."""
    text = "|".join(
        [account_id, row.identity, str(occurrence)]
        if row.identity
        else [
            account_id,
            row.transaction_date.isoformat(),
            row.direction,
            str(row.amount_minor),
            row.description.lower(),
            row.key,
            str(occurrence),
        ]
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _month_ok(month: str) -> str:
    try:
        return str(Month.parse(month))
    except ValueError as error:
        raise RefusedChangeError(str(error)) from None


class LedgerMixin:
    database: Database
    connection: sqlite3.Connection
    if TYPE_CHECKING:  # from TripMixin

        def sort_trips(self) -> int: ...
        def _release(self, t: TransactionRow) -> None: ...
        def _off_project(self, t: TransactionRow) -> None: ...

    # --- Reads ---------------------------------------------------------------------------

    def list_transactions(
        self, month: str | None = None, account_id: str | None = None
    ) -> list[TransactionRow]:
        where, params = [], []
        if month:
            where.append("t.transaction_date LIKE ?")
            params.append(f"{month}-%")
        if account_id:
            where.append("t.account_id = ?")
            params.append(account_id)
        rows = self.connection.execute(
            "SELECT t.id, t.account_id, t.transaction_date, t.amount_minor, t.direction, "
            "COALESCE(t.description, ''), t.counterparty, t.source_category, t.category_id, "
            "c.kind, t.transfer_id, t.excluded, t.import_batch_id, t.note, "
            "t.trip_id, t.trip_by_hand, t.original_amount, t.project_id, t.payment_id "
            "FROM transactions t LEFT JOIN categories c ON c.id = t.category_id "
            + ("WHERE " + " AND ".join(where) + " " if where else "")
            + "ORDER BY t.transaction_date DESC, t.created_at DESC, t.id",
            params,
        ).fetchall()
        return [
            TransactionRow(
                id=r[0],
                account_id=r[1],
                transaction_date=date.fromisoformat(r[2]),
                amount_minor=r[3],
                direction=r[4],
                description=r[5],
                counterparty=r[6],
                source_category=r[7],
                category_id=r[8],
                category_kind=r[9],
                transfer_id=r[10],
                excluded=bool(r[11]),
                import_batch_id=r[12],
                note=r[13],
                trip_id=r[14],
                trip_by_hand=bool(r[15]),
                original=r[16],
                project_id=r[17],
                payment_id=r[18],
            )
            for r in rows
        ]

    def transaction_months(self) -> list[str]:
        return [
            r[0]
            for r in self.connection.execute(
                "SELECT DISTINCT substr(transaction_date, 1, 7) FROM transactions ORDER BY 1 DESC"
            )
        ]

    def sent_to_revolut(self) -> list[tuple[date, int]]:
        """The money sent to Revolut, directly from a card or through Wise, set aside at import:
        what is spent from there is on the Revolut statement."""
        rows = self.connection.execute(
            "SELECT t.transaction_date, t.amount_minor FROM transactions t "
            "JOIN accounts a ON a.id = t.account_id WHERE a.account_type = 'credit_card' "
            f"AND t.direction = ? AND t.excluded = 1 AND {_TO_REVOLUT} "
            "UNION ALL SELECT t.transaction_date, t.amount_minor FROM transactions t "
            "JOIN import_batches b ON b.id = t.import_batch_id "
            "WHERE b.source_format = 'ubs_account' AND t.counterparty = ? AND t.direction = ?",
            (OUTFLOW, WISE, OUTFLOW),
        ).fetchall()
        return [(date.fromisoformat(r[0]), r[1]) for r in rows]

    def revolut_periods(self) -> list[tuple[date, date]]:
        """The periods covered by the Revolut statements imported."""
        return self._periods("revolut")

    def ubs_account_periods(self) -> list[tuple[date, date]]:
        """The periods covered by the UBS current account statements imported."""
        return self._periods("ubs_account")

    def _periods(self, source_format: str) -> list[tuple[date, date]]:
        rows = self.connection.execute(
            "SELECT period_start, period_end FROM import_batches WHERE source_format = ? "
            "AND status = 'committed' AND period_start IS NOT NULL AND period_end IS NOT NULL",
            (source_format,),
        ).fetchall()
        return [(date.fromisoformat(r[0]), date.fromisoformat(r[1])) for r in rows]

    def list_import_batches(self, cash_account: bool = False) -> list[BatchRecord]:
        """The statements imported, the latest first. The UBS cash account's only on demand:
        just its Wise and Revolut rows are kept, so it does not cover the account's flows."""
        formats = "'swisscard', 'ubs_card', 'revolut'" + (", 'ubs_account'" * cash_account)
        rows = self.connection.execute(
            "SELECT id, account_id, source_file, source_format, period_start, period_end, "
            "row_count, imported_at FROM import_batches WHERE source_kind = 'csv' "
            f"AND source_format IN ({formats}) "
            "ORDER BY imported_at DESC, id"
        ).fetchall()
        return [
            BatchRecord(
                r[0],
                r[1],
                r[2],
                r[3],
                date.fromisoformat(r[4]) if r[4] else None,
                date.fromisoformat(r[5]) if r[5] else None,
                r[6],
                r[7],
            )
            for r in rows
        ]

    def import_days(self, source_format: str) -> list[date]:
        """The days (UTC) on which files of this format were imported, newest first."""
        return [
            date.fromisoformat(r[0])
            for r in self.connection.execute(
                "SELECT DISTINCT substr(imported_at, 1, 10) FROM import_batches "
                "WHERE source_format = ? ORDER BY 1 DESC",
                (source_format,),
            )
        ]

    def statement_coverage(self) -> dict[str, list[tuple[date, date]]]:
        """Per account, the date ranges covered by imported statements."""
        coverage: dict[str, list[tuple[date, date]]] = {}
        for batch in self.list_import_batches():
            if batch.account_id and batch.period_start and batch.period_end:
                coverage.setdefault(batch.account_id, []).append(
                    (batch.period_start, batch.period_end)
                )
        return coverage

    # --- Statement import ----------------------------------------------------------------

    def commit_statement(self, account_id: str, statement: Statement) -> StatementResult:
        """Write a previewed statement: duplicates skipped, rules applied, transfers linked."""
        if statement.errors:
            raise RefusedChangeError(
                f"{len(statement.errors)} error(s) in the statement; nothing was written."
            )
        if not self.connection.execute(
            "SELECT 1 FROM accounts WHERE id = ?", (account_id,)
        ).fetchone():
            raise RefusedChangeError("Choose the account this statement belongs to.")

        has_data = self.connection.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] > 0
        backup_path = str(self.database.backup("pre-statement-import")) if has_data else None

        seen: Counter[tuple] = Counter()
        known: Counter[tuple] = Counter()  # rows of the file found by their fingerprint
        new_rows: list[tuple[str, StatementRow]] = []
        duplicates = 0
        for row in statement.rows:
            identity: tuple = (
                row.transaction_date,
                row.direction,
                row.amount_minor,
                row.description,
                row.key,
            )
            if row.identity:
                identity = (row.identity,)
            occurrence = seen[identity]
            seen[identity] += 1
            print_ = fingerprint(account_id, row, occurrence)
            if self.connection.execute(
                "SELECT 1 FROM transactions WHERE fingerprint = ?", (print_,)
            ).fetchone():
                duplicates += 1
                known[identity[:4]] += 1
            else:
                new_rows.append((print_, row))
        if statement.source_format == "ubs_account":
            kept = self._new_account_rows(account_id, new_rows, known)
            duplicates += len(new_rows) - len(kept)
            new_rows = kept

        revolut = statement.source_format == "revolut"
        if revolut and self.list_categories():
            if any(r.source_category == CASH_WITHDRAWAL for r in statement.rows):
                self.expense_category("Cash")
        self.learn_bank_categories(
            {r.source_category for r in statement.rows if r.direction == OUTFLOW}
        )
        rules = self.rule_specs()
        batch_id = str(uuid.uuid4())
        period = statement.period
        references = self.wise_references() | statement.wise_references
        inserted_ids: list[str] = []
        categorized = 0
        with self.connection:
            if references:
                self.connection.execute(
                    "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE "
                    "SET value = excluded.value, updated_at = CURRENT_TIMESTAMP",
                    (WISE_REFERENCES_KEY, " ".join(sorted(references))),
                )
            self.connection.execute(
                "INSERT INTO import_batches(id, source_file, source_kind, row_count, status, "
                "account_id, source_format, period_start, period_end) "
                "VALUES (?, ?, 'csv', ?, 'committed', ?, ?, ?, ?)",
                (
                    batch_id,
                    statement.source_file,
                    len(new_rows),
                    account_id,
                    statement.source_format,
                    period[0].isoformat() if period else None,
                    period[1].isoformat() if period else None,
                ),
            )
            if revolut and statement.own_name:
                self.connection.execute(
                    "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE "
                    "SET value = excluded.value, updated_at = CURRENT_TIMESTAMP",
                    (OWN_NAME_KEY, statement.own_name),
                )
            for print_, row in new_rows:
                category_id = self.category_of(
                    rules, row.description, row.counterparty, row.source_category, revolut
                )
                categorized += category_id is not None
                transaction_id = str(uuid.uuid4())
                inserted_ids.append(transaction_id)
                self.connection.execute(
                    "INSERT INTO transactions(id, account_id, transaction_date, amount_minor, "
                    "direction, description, counterparty, source_category, category_id, "
                    "excluded, fingerprint, import_batch_id, original_amount, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
                    (
                        transaction_id,
                        account_id,
                        row.transaction_date.isoformat(),
                        row.amount_minor,
                        row.direction,
                        row.description,
                        row.counterparty,
                        row.source_category,
                        category_id,
                        int(row.excluded),
                        print_,
                        batch_id,
                        row.original,
                    ),
                )
        linked = sum(self._link_existing_transfer(t) for t in inserted_ids)
        ignored = self._ignore_card_inflows(account_id, inserted_ids)
        top_ups = self._set_aside_top_ups(account_id, inserted_ids)
        on_trips = self.sort_trips() if revolut else 0
        return StatementResult(
            batch_id,
            backup_path,
            len(new_rows),
            duplicates,
            categorized,
            linked,
            ignored,
            top_ups,
            on_trips,
        )

    def category_of(
        self,
        rules: list[RuleSpec],
        description: str,
        counterparty: str | None,
        source_category: str | None,
        revolut: bool,
    ) -> str | None:
        """By the rules; else, for a Revolut card payment, by the merchant's name. Cash is cash,
        whatever the shop its machine is in."""
        if source_category == CASH_WITHDRAWAL:
            return match_category(rules, "", None, source_category)
        found = match_category(rules, description, counterparty, source_category)
        if found or not revolut or source_category:
            return found
        name = (merchant_category(description) or "").lower()
        return next(
            (
                c.id
                for c in self.list_categories()
                if c.kind == "expense" and c.name.lower() == name
            ),
            None,
        )

    def usual_category(self, t: TransactionRow) -> str | None:
        """The category an imported line gets when it is not part of a trip."""
        revolut = self.connection.execute(
            "SELECT 1 FROM import_batches WHERE id = ? AND source_format = 'revolut'",
            (t.import_batch_id,),
        ).fetchone()
        return self.category_of(
            self.rule_specs(), t.description, t.counterparty, t.source_category, bool(revolut)
        )

    def own_name(self) -> str | None:
        row = self.connection.execute(
            "SELECT value FROM settings WHERE key = ?", (OWN_NAME_KEY,)
        ).fetchone()
        return row[0] if row else None

    def wise_references(self) -> frozenset[str]:
        """The payment references that go to Wise, learned from the statements imported."""
        row = self.connection.execute(
            "SELECT value FROM settings WHERE key = ?", (WISE_REFERENCES_KEY,)
        ).fetchone()
        return frozenset(row[0].split()) if row else frozenset()

    def account_day_covered(self, day: date) -> bool:
        """A UBS current account statement imported has this whole day (its last day may have
        been cut by the download)."""
        return any(start <= day < end for start, end in self.ubs_account_periods())

    def _new_account_rows(
        self, account_id: str, rows: list[tuple[str, StatementRow]], known: Counter[tuple]
    ) -> list[tuple[str, StatementRow]]:
        """The rows not there yet. The CSV has a transaction number and the PDF none, so their
        fingerprints differ: compare day, direction, amount and text, as many times as each
        occurs. An assumed row of a day already covered is dropped: the CSV knew better."""
        spare: dict[tuple, int] = {}
        kept = []
        for print_, row in rows:
            same = (row.transaction_date, row.direction, row.amount_minor, row.description)
            if same not in spare:
                stored = self.connection.execute(
                    "SELECT COUNT(*) FROM transactions WHERE account_id = ? "
                    "AND transaction_date = ? AND direction = ? AND amount_minor = ? "
                    "AND description = ?",
                    (account_id, same[0].isoformat(), *same[1:]),
                ).fetchone()[0]
                spare[same] = stored - known[same]
            if spare[same] > 0:
                spare[same] -= 1
            elif not (row.assumed and self.account_day_covered(row.transaction_date)):
                kept.append((print_, row))
        return kept

    def _set_aside_top_ups(self, account_id: str, transaction_ids: list[str]) -> int:
        """A card payment into Revolut is a transfer, not spending: the Revolut statement has
        what is spent from there. Only when Revolut is one of the
        accounts, else the money would count nowhere. Undo one on the Transactions screen."""
        if not self.connection.execute(
            "SELECT 1 FROM accounts WHERE id = ? AND account_type = 'credit_card' "
            "AND EXISTS (SELECT 1 FROM accounts WHERE lower(name) LIKE '%revolut%')",
            (account_id,),
        ).fetchone():
            return 0
        with self.connection:
            return sum(
                self.connection.execute(
                    "UPDATE transactions AS t SET excluded = 1, updated_at = CURRENT_TIMESTAMP "
                    "WHERE t.id = ? AND t.direction = ? AND t.transfer_id IS NULL "
                    f"AND t.excluded = 0 AND {_TO_REVOLUT}",
                    (transaction_id, OUTFLOW),
                ).rowcount
                for transaction_id in transaction_ids
            )

    def _ignore_card_inflows(self, account_id: str, transaction_ids: list[str]) -> int:
        """Money into a credit card is a repayment, not income: mark it as neither income
        nor expense. Kept: credits linked to a transfer, and refunds that a rule put in an
        expense category. Undo one on the Transactions screen."""
        card = self.connection.execute(
            "SELECT 1 FROM accounts WHERE id = ? AND account_type = 'credit_card'", (account_id,)
        ).fetchone()
        if not card or not transaction_ids:
            return 0
        marks = ",".join("?" * len(transaction_ids))
        with self.connection:
            cursor = self.connection.execute(
                f"UPDATE transactions SET excluded = 1, updated_at = CURRENT_TIMESTAMP "
                f"WHERE id IN ({marks}) AND direction = 'inflow' AND transfer_id IS NULL "
                "AND excluded = 0 AND (category_id IS NULL OR category_id IN "
                "(SELECT id FROM categories WHERE kind = 'income'))",
                transaction_ids,
            )
        return cursor.rowcount

    def delete_import_batch(self, batch_id: str) -> Path:
        """Undo a statement import: its transactions go; transfers recorded stay."""
        if not self.connection.execute(
            "SELECT 1 FROM import_batches WHERE id = ? AND source_kind = 'csv' "
            "AND source_format IN ('swisscard', 'ubs_card', 'revolut', 'ubs_account')",
            (batch_id,),
        ).fetchone():
            raise RefusedChangeError("Unknown statement import.")
        backup = self.database.backup("pre-undo-import")
        with self.connection:
            self.connection.execute(
                "DELETE FROM transactions WHERE import_batch_id = ?", (batch_id,)
            )
            self.connection.execute("DELETE FROM import_batches WHERE id = ?", (batch_id,))
        return backup

    # --- Transfers ↔ transactions --------------------------------------------------------

    def _transaction(self, transaction_id: str) -> TransactionRow:
        row = self.connection.execute(
            "SELECT account_id FROM transactions WHERE id = ?", (transaction_id,)
        ).fetchone()
        if row is None:
            raise RefusedChangeError("Unknown transaction.")
        return next(t for t in self.list_transactions(account_id=row[0]) if t.id == transaction_id)

    def _link_existing_transfer(self, transaction_id: str) -> bool:
        """Link a transaction to a recorded transfer of the same amount, account, and
        direction, a few days apart, that has no transaction of this account yet."""
        t = self._transaction(transaction_id)
        if t.transfer_id or t.excluded:
            return False
        side_column = "from_account_id" if t.direction == OUTFLOW else "to_account_id"
        low = (t.transaction_date - timedelta(days=TRANSFER_MATCH_DAYS)).isoformat()
        high = (t.transaction_date + timedelta(days=TRANSFER_MATCH_DAYS)).isoformat()
        candidates = self.connection.execute(
            f"SELECT tr.id FROM transfers tr WHERE tr.{side_column} = ? "
            "AND tr.amount_minor = ? AND tr.transfer_date BETWEEN ? AND ? "
            "AND NOT EXISTS (SELECT 1 FROM transactions x WHERE x.transfer_id = tr.id "
            "AND x.account_id = ?) "
            "ORDER BY abs(julianday(tr.transfer_date) - julianday(?))",
            (t.account_id, t.amount_minor, low, high, t.account_id, t.transaction_date.isoformat()),
        ).fetchall()
        if not candidates:
            return False
        with self.connection:
            self.connection.execute(
                "UPDATE transactions SET transfer_id = ?, category_id = NULL, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (candidates[0][0], transaction_id),
            )
        return True

    def mark_as_transfer(self, transaction_id: str, other_account_id: str) -> str:
        """Declare a transaction a transfer with another own account.

        An existing matching transfer is reused; otherwise one is recorded. The other account's
        matching transaction, if imported, is linked too. Returns the transfer id.
        """
        t = self._transaction(transaction_id)
        if other_account_id == t.account_id:
            raise RefusedChangeError("A transfer needs two different accounts.")
        if not self.connection.execute(
            "SELECT 1 FROM accounts WHERE id = ?", (other_account_id,)
        ).fetchone():
            raise RefusedChangeError("Choose the other account of the transfer.")
        with self.connection:
            self._release(t)
        if not self._link_existing_transfer(transaction_id):
            source, target = (
                (t.account_id, other_account_id)
                if t.direction == OUTFLOW
                else (other_account_id, t.account_id)
            )
            transfer_id = str(uuid.uuid4())
            with self.connection:
                self.connection.execute(
                    "INSERT INTO transfers(id, transfer_date, from_account_id, to_account_id, "
                    "amount_minor, note, source) VALUES (?, ?, ?, ?, ?, ?, 'transaction')",
                    (
                        transfer_id,
                        t.transaction_date.isoformat(),
                        source,
                        target,
                        t.amount_minor,
                        t.description[:120] or None,
                    ),
                )
                self.connection.execute(
                    "UPDATE transactions SET transfer_id = ?, category_id = NULL, "
                    "excluded = 0, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (transfer_id, transaction_id),
                )
        transfer_id = self._transaction(transaction_id).transfer_id or ""
        # The other leg, if that account's statement was imported too.
        other_direction = INFLOW if t.direction == OUTFLOW else OUTFLOW
        low = (t.transaction_date - timedelta(days=TRANSFER_MATCH_DAYS)).isoformat()
        high = (t.transaction_date + timedelta(days=TRANSFER_MATCH_DAYS)).isoformat()
        leg = self.connection.execute(
            "SELECT id FROM transactions WHERE account_id = ? AND direction = ? "
            "AND amount_minor = ? AND transfer_id IS NULL AND transaction_date BETWEEN ? AND ? "
            "ORDER BY abs(julianday(transaction_date) - julianday(?)) LIMIT 1",
            (
                other_account_id,
                other_direction,
                t.amount_minor,
                low,
                high,
                t.transaction_date.isoformat(),
            ),
        ).fetchone()
        if leg:
            with self.connection:
                self.connection.execute(
                    "UPDATE transactions SET transfer_id = ?, category_id = NULL, excluded = 0, "
                    "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (transfer_id, leg[0]),
                )
        return transfer_id

    def unlink_transfer(self, transaction_id: str) -> None:
        """The transaction is not a transfer after all. The transfer itself stays recorded
        (delete it on the Transfers screen if it was wrong)."""
        self._transaction(transaction_id)
        with self.connection:
            self.connection.execute(
                "UPDATE transactions SET transfer_id = NULL, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (transaction_id,),
            )

    def set_excluded(self, transaction_id: str, excluded: bool) -> None:
        t = self._transaction(transaction_id)
        if t.transfer_id and excluded:
            raise RefusedChangeError("A transfer is already left out of income and expenses.")
        with self.connection:
            if excluded and t.project_id:
                self._off_project(t)
            self.connection.execute(
                "UPDATE transactions SET excluded = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (int(excluded), transaction_id),
            )

    # --- Categories ----------------------------------------------------------------------

    def list_categories(self) -> list[CategoryRecord]:
        rows = self.connection.execute(
            "SELECT id, name, kind FROM categories ORDER BY kind DESC, name"
        ).fetchall()
        return [CategoryRecord(*r) for r in rows]

    def _category(self, category_id: str) -> CategoryRecord:
        for category in self.list_categories():
            if category.id == category_id:
                return category
        raise RefusedChangeError("Unknown category.")

    def create_category(self, name: str, kind: str) -> str:
        name = name.strip()
        if not name:
            raise RefusedChangeError("A category needs a name.")
        if kind not in ("income", "expense"):
            raise RefusedChangeError("A category is either income or expense.")
        if any(c.name.lower() == name.lower() for c in self.list_categories()):
            raise RefusedChangeError(f"A category named {name!r} already exists.")
        category_id = str(uuid.uuid4())
        with self.connection:
            self.connection.execute(
                "INSERT INTO categories(id, name, kind) VALUES (?, ?, ?)",
                (category_id, name, kind),
            )
        return category_id

    def expense_category(self, name: str) -> str:
        """The id of this expense category, created if there is none."""
        for c in self.list_categories():
            if c.name.lower() == name.lower() and c.kind == "expense":
                return c.id
        category_id = str(uuid.uuid4())
        self.connection.execute(
            "INSERT INTO categories(id, name, kind) VALUES (?, ?, 'expense')", (category_id, name)
        )
        return category_id

    def update_category(self, category_id: str, name: str, kind: str) -> None:
        self._category(category_id)
        name = name.strip()
        if not name:
            raise RefusedChangeError("A category needs a name.")
        if kind not in ("income", "expense"):
            raise RefusedChangeError("A category is either income or expense.")
        if any(
            c.name.lower() == name.lower() and c.id != category_id for c in self.list_categories()
        ):
            raise RefusedChangeError(f"A category named {name!r} already exists.")
        with self.connection:
            self.connection.execute(
                "UPDATE categories SET name = ?, kind = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (name, kind, category_id),
            )

    def delete_category(self, category_id: str) -> None:
        """Delete a category; its transactions become uncategorized, its budget and rules go."""
        self._category(category_id)
        with self.connection:
            self.connection.execute(
                "UPDATE transactions SET category_id = NULL, updated_at = CURRENT_TIMESTAMP "
                "WHERE category_id = ?",
                (category_id,),
            )
            self.connection.execute("DELETE FROM budgets WHERE category_id = ?", (category_id,))
            self.connection.execute(
                "DELETE FROM category_rules WHERE category_id = ?", (category_id,)
            )
            self.connection.execute("DELETE FROM categories WHERE id = ?", (category_id,))

    def set_category(
        self, transaction_id: str, category_id: str | None, remember: str | None = None
    ) -> int:
        """Categorize one transaction. With ``remember`` ('description' or
        'source_category'), also add a rule and apply it to the uncategorized transactions.
        Returns how many other transactions the rule categorized."""
        t = self._transaction(transaction_id)
        if t.transfer_id and category_id:
            raise RefusedChangeError(
                "This transaction is a transfer between your accounts; unlink it first."
            )
        if category_id:
            self._category(category_id)
        with self.connection:
            # A line settled by hand stays: the trips' dates no longer move it. Another
            # category than its trip's or its project's takes it off.
            same = category_id == t.category_id
            if not same:
                self._release(t)
            stays = t.trip_id if same else None
            settled = t.trip_by_hand if same else category_id is not None
            self.connection.execute(
                "UPDATE transactions SET category_id = ?, trip_id = ?, trip_by_hand = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (category_id, stays, int(settled), transaction_id),
            )
        if not (remember and category_id):
            return 0
        if remember == DESCRIPTION:
            pattern = (t.counterparty or t.description).strip().lower()
        elif remember == SOURCE_CATEGORY:
            pattern = (t.source_category or "").strip().lower()
        else:
            raise RefusedChangeError(f"Unknown rule field {remember!r}.")
        if not pattern:
            raise RefusedChangeError("Nothing to build a rule from on this transaction.")
        self.add_rule(remember, pattern, category_id)
        return self.apply_rules()

    # --- Rules ---------------------------------------------------------------------------

    def list_rules(self) -> list[RuleRecord]:
        rows = self.connection.execute(
            "SELECT id, match_field, pattern, category_id FROM category_rules "
            "ORDER BY match_field, pattern"
        ).fetchall()
        return [RuleRecord(*r) for r in rows]

    def rule_specs(self) -> list[RuleSpec]:
        return [RuleSpec(r.match_field, r.pattern, r.category_id) for r in self.list_rules()]

    def add_rule(self, match_field: str, pattern: str, category_id: str) -> None:
        if match_field not in (DESCRIPTION, SOURCE_CATEGORY):
            raise RefusedChangeError(f"Unknown rule field {match_field!r}.")
        self._category(category_id)
        pattern = pattern.strip().lower()
        if not pattern:
            raise RefusedChangeError("A rule needs a text to match.")
        with self.connection:
            self.connection.execute(
                "INSERT INTO category_rules(id, match_field, pattern, category_id) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(match_field, pattern) DO UPDATE SET "
                "category_id = excluded.category_id, updated_at = CURRENT_TIMESTAMP",
                (str(uuid.uuid4()), match_field, pattern, category_id),
            )

    def delete_rule(self, rule_id: str) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM category_rules WHERE id = ?", (rule_id,))

    def apply_rules(self) -> int:
        """Categorize uncategorized, non-transfer transactions with the rules."""
        rules = self.rule_specs()
        changed = 0
        with self.connection:
            for t in self.list_transactions():
                if t.category_id or t.transfer_id or t.excluded:
                    continue
                text = "" if t.source_category == CASH_WITHDRAWAL else t.description
                category_id = match_category(
                    rules, text, t.counterparty if text else None, t.source_category
                )
                if category_id:
                    self.connection.execute(
                        "UPDATE transactions SET category_id = ?, "
                        "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (category_id, t.id),
                    )
                    changed += 1
        return changed

    # --- Default card categories ---------------------------------------------------------

    def learn_bank_categories(self, extra: set[str | None] | None = None) -> int:
        """Add a bank-category rule for each card merchant type of a purchase that has none,
        to its default category (engine.card_categories), if that category exists. Merchant
        types are learned from purchases only, so a repayment ("Payment") never gets one.
        Returns the number of rules added."""
        names = {c.name.lower(): c.id for c in self.list_categories() if c.kind == "expense"}
        if not names:
            return 0
        known = {r.pattern for r in self.list_rules() if r.match_field == SOURCE_CATEGORY}
        types = {
            r[0]
            for r in self.connection.execute(
                "SELECT DISTINCT source_category FROM transactions WHERE direction = 'outflow' "
                "AND source_category IS NOT NULL"
            )
        } | {t for t in (extra or set()) if t}
        added = 0
        for merchant_type in sorted(types):
            target = default_category(merchant_type)
            if merchant_type.strip().lower() in known or target is None:
                continue
            if target.lower() in names:
                self.add_rule(SOURCE_CATEGORY, merchant_type, names[target.lower()])
                known.add(merchant_type.strip().lower())
                added += 1
        return added

    def setup_default_categories(self) -> tuple[int, int, int, Path]:
        """Create the default card categories that do not exist yet, a rule for each merchant
        type of the card's purchases, and categorize the transactions without a category.
        A merchant refund ignored as "money into the card" counts again, in its category.
        Returns (categories created, rules added, transactions categorized, backup)."""
        backup = self.database.backup("pre-default-categories")
        existing = {c.name.lower() for c in self.list_categories()}
        created = 0
        for name in CATEGORY_NAMES:
            if name.lower() not in existing:
                self.create_category(name, "expense")
                created += 1
        rules = self.learn_bank_categories()
        learned = {r.pattern for r in self.list_rules() if r.match_field == SOURCE_CATEGORY}
        with self.connection:
            for t in self.list_transactions():
                if (
                    t.excluded
                    and t.direction == INFLOW
                    and not t.transfer_id
                    and (t.source_category or "").strip().lower() in learned
                ):
                    self.connection.execute(
                        "UPDATE transactions SET excluded = 0, updated_at = CURRENT_TIMESTAMP "
                        "WHERE id = ?",
                        (t.id,),
                    )
        return created, rules, self.apply_rules(), backup

    # --- Budgets -------------------------------------------------------------------------

    def list_budgets(self) -> list[BudgetRecord]:
        rows = self.connection.execute(
            "SELECT category_id, month, amount_minor FROM budgets ORDER BY month, category_id"
        ).fetchall()
        return [BudgetRecord(*r) for r in rows]

    def set_budget(self, category_id: str, month: str, amount_minor: int | None) -> None:
        """Set a category's monthly budget from ``month`` on. None removes that month's row
        (an earlier budget then applies again)."""
        self._category(category_id)
        _month_ok(month)
        with self.connection:
            if amount_minor is None:
                self.connection.execute(
                    "DELETE FROM budgets WHERE category_id = ? AND month = ?",
                    (category_id, month),
                )
                return
            if amount_minor < 0:
                raise RefusedChangeError("A budget is a positive amount.")
            self.connection.execute(
                "INSERT INTO budgets(id, category_id, month, amount_minor) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(category_id, month) DO UPDATE SET "
                "amount_minor = excluded.amount_minor, updated_at = CURRENT_TIMESTAMP",
                (str(uuid.uuid4()), category_id, month, amount_minor),
            )

    # --- Budget import from the workbook -------------------------------------------------

    def commit_budget_import(self, staged: BudgetImport, month: str) -> BudgetResult:
        """Create missing categories, set their budget from ``month`` on, add bank rules.
        Existing categories are matched by name (case ignored) and keep their kind."""
        if staged.errors:
            raise RefusedChangeError(
                f"{len(staged.errors)} error(s) in the Budget sheet; nothing was written."
            )
        _month_ok(month)
        backup = str(self.database.backup("pre-budget-import"))
        existing = {c.name.lower(): c.id for c in self.list_categories()}
        created = 0
        for line in staged.lines:
            if line.name.lower() not in existing:
                existing[line.name.lower()] = self.create_category(line.name, line.kind)
                created += 1
            self.set_budget(existing[line.name.lower()], month, line.amount_minor)
        for bank, category in staged.rules:
            self.add_rule(SOURCE_CATEGORY, bank, existing[category.lower()])
        categorized = self.apply_rules()
        return BudgetResult(backup, created, len(staged.lines), len(staged.rules), categorized)
