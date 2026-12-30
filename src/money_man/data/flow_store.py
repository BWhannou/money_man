"""Storage for the money put into and taken out of accounts (``account_flows``).

``Repository`` inherits these methods. The flows come from a bank's transaction list,
imported once a year (``ubs_transactions_import``); each import covers a period, recorded
in ``import_batches`` (format ``ubs_transactions``, ``period_start`` to ``period_end``).
Importing a period again replaces that account's flows in the period.
"""

import sqlite3
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from ..engine.trade_check import BankTrade
from .database import Database
from .errors import RefusedChangeError
from .ubs_transactions_import import FORMAT as FLOWS_FORMAT
from .ubs_transactions_import import UbsTransactionList

UBS_PORTFOLIO_KEY = "ubs.portfolio."  # + the portfolio number (shared with the positions)


@dataclass(frozen=True)
class FlowImport:
    """One portfolio's transaction list, going into an account."""

    account_id: str
    portfolio: UbsTransactionList
    period: tuple[date, date]  # trade dates
    record: Sequence[BankTrade] = ()  # trades missing in the app, to record
    fix: Sequence[tuple[str, BankTrade]] = ()  # (recorded trade, the bank's): amount and units
    remove: Sequence[str] = ()  # recorded trades the bank does not have


@dataclass(frozen=True)
class AccountFlow:
    account_id: str
    flow_date: date
    kind: str  # "money in", "money out", "distribution" or "other"
    amount_minor: int  # + put in, - taken out; a distribution: its amount (> 0)
    trade_date: date | None = None  # when ordered; ``flow_date`` is when booked

    @property
    def flow_minor(self) -> int:
        """Money put in (+) or taken out (-); 0 for a distribution and the rest."""
        return self.amount_minor if self.kind in ("money in", "money out") else 0


@dataclass(frozen=True)
class FlowPeriod:
    account_id: str
    start: date
    end: date

    def covers(self, start: date, end: date) -> bool:
        """Every flow after ``start`` up to ``end`` is known."""
        return self.start <= start and end <= self.end


class FlowMixin:
    database: Database
    connection: sqlite3.Connection

    def account_flows(self) -> list[AccountFlow]:
        rows = self.connection.execute(
            "SELECT account_id, flow_date, kind, amount_minor, trade_date FROM account_flows "
            "ORDER BY flow_date, account_id"
        ).fetchall()
        return [
            AccountFlow(
                r[0],
                date.fromisoformat(r[1]),
                r[2],
                r[3],
                date.fromisoformat(r[4]) if r[4] else None,
            )
            for r in rows
        ]

    def flow_periods(self) -> list[FlowPeriod]:
        """The periods whose flows are imported, per account, oldest first."""
        rows = self.connection.execute(
            "SELECT account_id, period_start, period_end FROM import_batches "
            "WHERE source_format = ? AND status = 'committed' AND account_id IS NOT NULL "
            "AND period_start IS NOT NULL AND period_end IS NOT NULL "
            "ORDER BY period_start",
            (FLOWS_FORMAT,),
        ).fetchall()
        return [FlowPeriod(r[0], date.fromisoformat(r[1]), date.fromisoformat(r[2])) for r in rows]

    def commit_ubs_transactions(
        self, source_file: str, imports: Sequence[FlowImport]
    ) -> tuple[str, int, int]:
        """Store each portfolio's transactions as its account's flows over its period
        (trade dates), replacing the flows already there in the period, and correct the
        app's trades to the bank's (``FlowImport``: record the missing ones, fix the
        amounts, remove the ones the bank does not have, with their transfer) without
        changing positions, which the positions export sets; one backup first. Each
        portfolio's account is remembered. Returns (backup path, flows written, trades
        corrected)."""
        backup = str(self.database.backup("pre-ubs-transactions"))
        written = recorded = 0
        with self.connection:
            for item in imports:
                account_id, portfolio = item.account_id, item.portfolio
                start, end = item.period
                self.connection.execute(
                    "DELETE FROM account_flows WHERE account_id = ? AND trade_date BETWEEN ? AND ?",
                    (account_id, start.isoformat(), end.isoformat()),
                )
                batch_id = str(uuid.uuid4())
                self.connection.execute(
                    "INSERT INTO import_batches(id, source_file, source_kind, row_count, "
                    "status, account_id, source_format, period_start, period_end) "
                    "VALUES (?, ?, 'csv', ?, 'committed', ?, ?, ?, ?)",
                    (
                        batch_id,
                        source_file,
                        len(portfolio.transactions),
                        account_id,
                        FLOWS_FORMAT,
                        start.isoformat(),
                        end.isoformat(),
                    ),
                )
                for t in portfolio.transactions:
                    if not start <= t.trade_date <= end:
                        continue
                    self.connection.execute(
                        "INSERT INTO account_flows(id, account_id, flow_date, trade_date, "
                        "kind, amount_minor, description, isin, reference, import_batch_id) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            str(uuid.uuid4()),
                            account_id,
                            t.booked.isoformat(),
                            t.trade_date.isoformat(),
                            t.kind,
                            t.flow_minor if t.flow_minor else t.amount_minor,
                            t.description,
                            t.isin or None,
                            t.reference or None,
                            batch_id,
                        ),
                    )
                    written += 1
                for trade in item.record:
                    instrument_id = trade.instrument_id
                    if instrument_id is None:
                        # A fund sold before the positions export: the app never held it.
                        if not trade.isin:
                            raise RefusedChangeError(f"{trade.label}: the list gives no ISIN.")
                        instrument_id = trade.isin
                        self.connection.execute(
                            "INSERT INTO instruments(id, name, isin) VALUES (?, ?, ?) "
                            "ON CONFLICT(id) DO NOTHING",
                            (instrument_id, trade.name or instrument_id, trade.isin),
                        )
                    self.connection.execute(
                        "INSERT INTO investment_trades(id, account_id, instrument_id, "
                        "trade_date, units, cash_minor, cost_basis_change_minor, "
                        "import_batch_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            str(uuid.uuid4()),
                            account_id,
                            instrument_id,
                            trade.trade_date.isoformat(),
                            str(trade.units),
                            trade.cash_minor,
                            trade.cash_minor,
                            batch_id,
                        ),
                    )
                    recorded += 1
                for trade_id, trade in item.fix:
                    self.connection.execute(
                        # One recorded by hand changed its position: what "Undo" gives back.
                        "UPDATE investment_trades SET units = ?, cash_minor = ?, "
                        "cost_basis_change_minor = CASE WHEN import_batch_id IS NULL "
                        "THEN cost_basis_change_minor ELSE ? END WHERE id = ? AND account_id = ?",
                        (
                            str(trade.units),
                            trade.cash_minor,
                            trade.cash_minor,
                            trade_id,
                            account_id,
                        ),
                    )
                    self.connection.execute(
                        "UPDATE transfers SET amount_minor = ? WHERE id = "
                        "(SELECT transfer_id FROM investment_trades WHERE id = ?)",
                        (abs(trade.cash_minor), trade_id),
                    )
                    recorded += 1
                for trade_id in item.remove:
                    transfer = self.connection.execute(
                        "SELECT transfer_id FROM investment_trades WHERE id = ? AND account_id = ?",
                        (trade_id, account_id),
                    ).fetchone()
                    self.connection.execute(
                        "DELETE FROM investment_trades WHERE id = ? AND account_id = ?",
                        (trade_id, account_id),
                    )
                    if transfer and transfer[0]:
                        self.connection.execute(
                            "DELETE FROM transfers WHERE id = ?", (transfer[0],)
                        )
                    recorded += 1
                self.connection.execute(
                    "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) "
                    "DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP",
                    (UBS_PORTFOLIO_KEY + portfolio.number, account_id),
                )
        return backup, written, recorded
