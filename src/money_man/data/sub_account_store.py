"""An account kept as sub-accounts at the bank (schema 027): each fund's units per
sub-account, the monthly increments from the standing order, the yearly check
(engine/sub_accounts.py, docs/pillar3a.md)."""

import sqlite3
import uuid
from collections.abc import Iterable, Sequence
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from ..engine.sub_accounts import Increment
from ..models.money import round_to_minor
from ..models.month import Month
from .database import Database
from .errors import RefusedChangeError
from .ubs_transactions_import import FORMAT as FLOWS_FORMAT

CASH_ID = "CASH-CHF"
CASH_TYPE = "Cash"
_PREFIX = "sub_accounts."


def setting_key(account_id: str, name: str) -> str:
    """checked_on (YYYY-MM-DD), applied_through (YYYY-MM) or receiving (last 4 digits)."""
    return f"{_PREFIX}{account_id}.{name}"


class SubAccountMixin:
    database: Database
    connection: sqlite3.Connection

    if TYPE_CHECKING:  # provided by Repository

        def get_setting(self, key: str) -> str | None: ...

    def sub_account_ids(self) -> list[str]:
        """The accounts kept as sub-accounts."""
        rows = self.connection.execute(
            "SELECT DISTINCT account_id FROM sub_account_units ORDER BY account_id"
        ).fetchall()
        return [r[0] for r in rows]

    def sub_account_units(self, account_id: str) -> dict[tuple[str, str], tuple[Decimal, Decimal]]:
        """(sub-account, instrument) -> (units now, units confirmed at the last check)."""
        rows = self.connection.execute(
            "SELECT sub_account, instrument_id, units, checked_units FROM sub_account_units "
            "WHERE account_id = ?",
            (account_id,),
        ).fetchall()
        return {(r[0], r[1]): (Decimal(r[2]), Decimal(r[3])) for r in rows}

    def sub_account_state(self, account_id: str) -> tuple[date | None, Month | None, str | None]:
        """(checked on, increments applied through, the sub-account the standing order
        goes to)."""
        checked = self.get_setting(setting_key(account_id, "checked_on"))
        applied = self.get_setting(setting_key(account_id, "applied_through"))
        return (
            date.fromisoformat(checked) if checked else None,
            Month.parse(applied) if applied else None,
            self.get_setting(setting_key(account_id, "receiving")),
        )

    def _set(self, account_id: str, name: str, value: str) -> None:
        self.connection.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE "
            "SET value = excluded.value, updated_at = CURRENT_TIMESTAMP",
            (setting_key(account_id, name), value),
        )

    def _position_id(self, account_id: str, instrument_id: str) -> str:
        row = self.connection.execute(
            "SELECT id FROM positions WHERE account_id = ? AND instrument_id = ?",
            (account_id, instrument_id),
        ).fetchone()
        if row is not None:
            return row[0]
        if instrument_id != CASH_ID:
            raise RefusedChangeError(f"{instrument_id}: no such position in the account.")
        self.connection.execute(
            "INSERT OR IGNORE INTO instruments(id, name, instrument_type) VALUES (?, ?, ?)",
            (CASH_ID, "Cash in the account", CASH_TYPE),
        )
        position_id = str(uuid.uuid4())
        self.connection.execute(
            "INSERT INTO positions(id, account_id, instrument_id, quantity, cost_basis_minor, "
            "asset_class) VALUES (?, ?, ?, '0', 0, 'Cash')",
            (position_id, account_id, CASH_ID),
        )
        return position_id

    def _quantity(self, position_id: str) -> Decimal:
        row = self.connection.execute(
            "SELECT quantity FROM positions WHERE id = ?", (position_id,)
        ).fetchone()
        return Decimal(row[0]) if row else Decimal(0)

    def _replace_flows(
        self,
        account_id: str,
        flows: Sequence[tuple[date, str, int, str]],
        period: tuple[date, date],
        source_file: str,
    ) -> None:
        start, end = period
        self.connection.execute(
            "DELETE FROM account_flows WHERE account_id = ? AND trade_date BETWEEN ? AND ?",
            (account_id, start.isoformat(), end.isoformat()),
        )
        batch_id = str(uuid.uuid4())
        kept = [f for f in flows if start <= f[0] <= end]
        self.connection.execute(
            "INSERT INTO import_batches(id, source_file, source_kind, row_count, status, "
            "account_id, source_format, period_start, period_end) "
            "VALUES (?, ?, 'manual', ?, 'committed', ?, ?, ?, ?)",
            (
                batch_id,
                source_file or "UBS 3a transaction lists",
                len(kept),
                account_id,
                FLOWS_FORMAT,
                start.isoformat(),
                end.isoformat(),
            ),
        )
        for day, kind, amount, label in kept:
            self.connection.execute(
                "INSERT INTO account_flows(id, account_id, flow_date, trade_date, kind, "
                "amount_minor, description, import_batch_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(uuid.uuid4()),
                    account_id,
                    day.isoformat(),
                    day.isoformat(),
                    kind,
                    amount,
                    label,
                    batch_id,
                ),
            )

    def _sync_position(self, account_id: str, instrument_id: str, cost_minor: int = 0) -> None:
        """Set the position's units to the sum of its sub-accounts (and add to its cost)."""
        total = self.connection.execute(
            "SELECT units FROM sub_account_units WHERE account_id = ? AND instrument_id = ?",
            (account_id, instrument_id),
        ).fetchall()
        units = sum((Decimal(r[0]) for r in total), Decimal(0))
        position_id = self._position_id(account_id, instrument_id)
        self.connection.execute(
            "UPDATE positions SET quantity = ?, cost_basis_minor = cost_basis_minor + ?, "
            "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (f"{units.normalize():f}", cost_minor, position_id),
        )

    def apply_increments(
        self, account_id: str, found: Iterable[Increment], through: Month, sub_account: str
    ) -> int:
        """Add the estimated purchases to the sub-account that receives the standing order
        and to the account's positions (their cost too); no trade is recorded. A backup is
        made first when there is one."""
        found = list(found)
        if found:
            self.database.backup("pre-sub-account-increment")
        with self.connection:
            for item in found:
                row = self.connection.execute(
                    "SELECT units FROM sub_account_units WHERE account_id = ? AND sub_account = ? "
                    "AND instrument_id = ?",
                    (account_id, sub_account, item.instrument_id),
                ).fetchone()
                units = (Decimal(row[0]) if row else Decimal(0)) + item.units
                self.connection.execute(
                    "INSERT INTO sub_account_units(account_id, sub_account, instrument_id, units, "
                    "checked_units) VALUES (?, ?, ?, ?, '0') "
                    "ON CONFLICT(account_id, sub_account, instrument_id) "
                    "DO UPDATE SET units = excluded.units",
                    (account_id, sub_account, item.instrument_id, f"{units.normalize():f}"),
                )
                # Added to the position, not recomputed from the sub-accounts: a purchase
                # recorded by hand in between keeps its units (the yearly check sets both).
                position_id = self._position_id(account_id, item.instrument_id)
                self.connection.execute(
                    "UPDATE positions SET quantity = CAST(? AS TEXT), "
                    "cost_basis_minor = cost_basis_minor + ?, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ?",
                    (
                        f"{(self._quantity(position_id) + item.units).normalize():f}",
                        item.amount_minor,
                        position_id,
                    ),
                )
            self._set(account_id, "applied_through", str(through))
        return len(found)

    def save_sub_account_check(
        self,
        account_id: str,
        units: dict[tuple[str, str], Decimal],
        cash: dict[str, Decimal],
        checked_on: date,
        receiving: str,
        flows: Sequence[tuple[date, str, int, str]] = (),
        period: tuple[date, date] | None = None,
        source_file: str = "",
    ) -> str:
        """The yearly check: replace the sub-accounts' units with the confirmed ones (and the
        cash, per sub-account), set the account's positions to their sums, and restart the
        monthly increments from the check's month. The lists' payments in, distributions and
        interest become the account's flows over ``period`` (replacing those there), which
        check the year-on-year split on the Overview. Returns the backup's path."""
        if not units:
            raise RefusedChangeError("No units to save.")
        for (sub, _), value in units.items():
            if len(sub) != 4 or value < 0:
                raise RefusedChangeError("Each sub-account needs 4 digits and units of 0 or more.")
        backup = str(self.database.backup("pre-sub-account-check"))
        rows = dict(units)
        for sub, amount in cash.items():
            rows[(sub, CASH_ID)] = amount
        with self.connection:
            previous = {
                r[0]
                for r in self.connection.execute(
                    "SELECT instrument_id FROM sub_account_units WHERE account_id = ?",
                    (account_id,),
                ).fetchall()
            }
            self.connection.execute(
                "DELETE FROM sub_account_units WHERE account_id = ?", (account_id,)
            )
            if any(i == CASH_ID for _, i in rows):
                self._position_id(account_id, CASH_ID)
            for (sub, instrument_id), value in sorted(rows.items()):
                text = f"{value.normalize():f}"
                self.connection.execute(
                    "INSERT INTO sub_account_units(account_id, sub_account, instrument_id, units, "
                    "checked_units) VALUES (?, ?, ?, ?, ?)",
                    (account_id, sub, instrument_id, text, text),
                )
            for instrument_id in previous | {i for _, i in rows}:
                self._sync_position(account_id, instrument_id)
            cash_units = sum(cash.values(), Decimal(0))
            self.connection.execute(
                "UPDATE positions SET cost_basis_minor = ? "
                "WHERE account_id = ? AND instrument_id = ?",
                (round_to_minor(cash_units)[0], account_id, CASH_ID),
            )
            if period is not None:
                self._replace_flows(account_id, flows, period, source_file)
            self._set(account_id, "checked_on", checked_on.isoformat())
            self._set(account_id, "applied_through", str(Month.of(checked_on)))
            self._set(account_id, "receiving", receiving)
        return backup
