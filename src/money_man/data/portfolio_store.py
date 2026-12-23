"""Storage for instruments, positions, prices, the equity plan, and settings (Phase 4).

``Repository`` inherits these methods. Quantities and prices are decimal strings; a price is
CHF per unit.
"""

import sqlite3
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

from ..engine.portfolio import PositionRow, Trade, split_by_rule
from ..models.equity_plan import (
    AwardKind,
    AwardStatus,
    EquityPlanAward,
    EquityPlanPurchase,
    EquityPlanSale,
    EquityPlanSaleLot,
    LotSource,
)
from ..models.money import from_minor
from .database import Database
from .equity_import import INSTRUMENT_ID, INSTRUMENT_NAME, EquityImport
from .equity_sale_import import SaleConfirmation
from .errors import RefusedChangeError
from .flow_store import UBS_PORTFOLIO_KEY
from .investments_import import InvestmentsImport
from .market_prices import HISTORY_SOURCE, SOURCE, HistoryPrice, InstrumentRef, PriceUpdate
from .ubs_positions_import import FORMAT as UBS_FORMAT
from .ubs_positions_import import UbsPortfolio

WITHHOLDING_KEY = "equity_plan.withholding_rate"
TRADES_TRACKED_KEY = "investments.trades_tracked_from"
CASH_ID = "CASH-CHF"  # cash kept in an investment account (a fund account), worth 1 CHF a unit
CASH_TYPE = "Cash"
WHOLE_UNIT_TYPES = frozenset({"ETF", "STOCK"})  # bought in whole units only
MONEY_IN_KEY = "investments.money_in."  # + account: how money put in is invested
BY_HAND, BY_RULE = "by_hand", "rule"  # each fund bought by hand / split by the rule
MIX_TOLERANCE = Decimal("0.0001")
MAX_EXPENSE_RATIO = Decimal("0.1")


@dataclass(frozen=True)
class InstrumentMix:
    """A fund's split by asset class (weights add up to 1), from its factsheet of ``as_of``."""

    as_of: date
    parts: tuple[tuple[str, Decimal], ...]


def _decimal(text: str | None) -> Decimal | None:
    if text is None or text == "":
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


class PortfolioMixin:
    database: Database
    connection: sqlite3.Connection

    if TYPE_CHECKING:  # provided by Repository

        def add_transfer(
            self,
            day: date,
            from_account_id: str,
            to_account_id: str,
            amount_minor: int,
            note: str | None = None,
        ) -> str: ...

        def set_balance(
            self, day: date, account_id: str, amount_minor: int, note: str | None = None
        ) -> None: ...

    # --- Settings ------------------------------------------------------------------------

    def get_setting(self, key: str) -> str | None:
        row = self.connection.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_setting(self, key: str, value: str | None) -> None:
        with self.connection:
            if value is None:
                self.connection.execute("DELETE FROM settings WHERE key = ?", (key,))
            else:
                self.connection.execute(
                    "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE "
                    "SET value = excluded.value, updated_at = CURRENT_TIMESTAMP",
                    (key, value),
                )

    # --- Instruments and prices ----------------------------------------------------------

    def upsert_instrument(
        self,
        instrument_id: str,
        name: str,
        instrument_type: str | None = None,
        listing_currency: str | None = None,
        expense_ratio: Decimal | None = None,
    ) -> None:
        instrument_id = instrument_id.strip().upper()
        if not instrument_id:
            raise RefusedChangeError("An instrument needs a ticker symbol.")
        with self.connection:
            self.connection.execute(
                "INSERT INTO instruments(id, name, instrument_type, listing_currency, "
                "expense_ratio) VALUES (?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "name = excluded.name, "
                "instrument_type = COALESCE(excluded.instrument_type, instrument_type), "
                "listing_currency = COALESCE(excluded.listing_currency, listing_currency), "
                "expense_ratio = COALESCE(excluded.expense_ratio, expense_ratio), "
                "updated_at = CURRENT_TIMESTAMP",
                (
                    instrument_id,
                    name.strip() or instrument_id,
                    instrument_type,
                    listing_currency,
                    None if expense_ratio is None else str(expense_ratio),
                ),
            )

    def set_price(
        self, instrument_id: str, day: date, price: Decimal, source: str = "manual"
    ) -> None:
        if price < 0:
            raise RefusedChangeError("A price cannot be negative.")
        if not self.connection.execute(
            "SELECT 1 FROM instruments WHERE id = ?", (instrument_id,)
        ).fetchone():
            raise RefusedChangeError(f"Unknown instrument {instrument_id!r}.")
        with self.connection:
            self.connection.execute(
                "INSERT INTO prices(instrument_id, price_date, price, source) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(instrument_id, price_date) DO UPDATE SET price = excluded.price, "
                "source = excluded.source, updated_at = CURRENT_TIMESTAMP",
                (instrument_id, day.isoformat(), str(price), source),
            )

    def listing_currencies(self) -> dict[str, str]:
        """The currency each instrument is listed in, where known."""
        rows = self.connection.execute(
            "SELECT id, listing_currency FROM instruments WHERE listing_currency IS NOT NULL"
        ).fetchall()
        return {r[0]: r[1].upper() for r in rows}

    def price_instruments(self) -> list[InstrumentRef]:
        """Instruments whose price matters: held positions, FX rates, and the equity plan."""
        rows = self.connection.execute(
            "SELECT i.id, i.name, i.instrument_type, i.quote_symbol, "
            "(SELECT price FROM prices x WHERE x.instrument_id = i.id "
            " ORDER BY price_date DESC LIMIT 1), "
            "(SELECT MAX(price_date) FROM prices x WHERE x.instrument_id = i.id) "
            "FROM instruments i WHERE coalesce(i.instrument_type, '') <> 'Cash' AND ("
            "upper(coalesce(i.instrument_type, '')) = 'FX' "
            "OR i.id IN (SELECT instrument_id FROM positions WHERE CAST(quantity AS REAL) <> 0) "
            "OR i.id IN (SELECT instrument_id FROM equity_plan_purchases)) "
            "ORDER BY i.instrument_type = 'FX', i.id"
        ).fetchall()
        return [
            InstrumentRef(
                r[0], r[1], r[2], r[3], _decimal(r[4]), date.fromisoformat(r[5]) if r[5] else None
            )
            for r in rows
        ]

    def market_history(self, series: str) -> dict[str, float]:
        """A stored monthly series: month -> value."""
        rows = self.connection.execute(
            "SELECT month, value FROM market_history WHERE series = ? ORDER BY month", (series,)
        ).fetchall()
        return {month: float(value) for month, value in rows}

    def market_history_info(self) -> dict[str, tuple[str, str, str]]:
        """series -> (first month, last month, fetched on)."""
        rows = self.connection.execute(
            "SELECT series, MIN(month), MAX(month), MAX(fetched_on) FROM market_history "
            "GROUP BY series"
        ).fetchall()
        return {r[0]: (r[1], r[2], r[3]) for r in rows}

    def replace_market_history(
        self, series: str, rows: list[tuple[str, Decimal]], source: str, fetched_on: date
    ) -> int:
        """Replace a whole series (a fetch gives the full history again)."""
        with self.connection:
            self.connection.execute("DELETE FROM market_history WHERE series = ?", (series,))
            self.connection.executemany(
                "INSERT INTO market_history(series, month, value, source, fetched_on) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    (series, month, str(value), source, fetched_on.isoformat())
                    for month, value in rows
                ],
            )
        return len(rows)

    def commit_prices(self, updates: list[PriceUpdate]) -> int:
        """Save fetched prices (CHF, dated by the quote's close) and remember the symbols."""
        with self.connection:
            for u in updates:
                self.connection.execute(  # e.g. the employer share before the first import
                    "INSERT OR IGNORE INTO instruments(id, name, instrument_type) VALUES (?, ?, ?)",
                    (u.instrument.id, u.instrument.name, u.instrument.instrument_type),
                )
                self.connection.execute(
                    "INSERT INTO prices(instrument_id, price_date, price, source, quote_price, "
                    "quote_currency) VALUES (?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(instrument_id, price_date) DO UPDATE SET "
                    "price = excluded.price, source = excluded.source, "
                    "quote_price = excluded.quote_price, quote_currency = excluded.quote_currency, "
                    "updated_at = CURRENT_TIMESTAMP",
                    (
                        u.instrument.id,
                        u.quote.day.isoformat(),
                        str(u.chf_price),
                        SOURCE,
                        str(u.quote.price),
                        u.quote.currency,
                    ),
                )
                self.connection.execute(
                    "UPDATE instruments SET quote_symbol = ?, updated_at = CURRENT_TIMESTAMP "
                    "WHERE id = ?",
                    (u.quote.symbol, u.instrument.id),
                )
        return len(updates)

    def set_expense_ratio(self, instrument_id: str, ratio: Decimal | None) -> None:
        """A fund's ongoing costs (0.0025 = 0.25 % a year), for every account holding it;
        None clears it."""
        if ratio is not None and not 0 <= ratio < MAX_EXPENSE_RATIO:
            raise RefusedChangeError("Ongoing costs must be between 0 % and 10 % a year.")
        with self.connection:
            changed = self.connection.execute(
                "UPDATE instruments SET expense_ratio = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                (None if ratio is None else str(ratio.normalize()), instrument_id),
            ).rowcount
        if not changed:
            raise RefusedChangeError(f"Unknown instrument {instrument_id!r}.")

    def year_start_prices(self, year: int) -> dict[str, Decimal]:
        """Each instrument's last CHF price before 1 January of ``year`` (the base of a
        year-to-date change); an instrument without one is left out."""
        return {
            instrument_id: Decimal(price)
            for instrument_id, price in self.connection.execute(
                """
                SELECT p.instrument_id, p.price FROM prices p
                WHERE p.price_date = (
                    SELECT MAX(x.price_date) FROM prices x
                    WHERE x.instrument_id = p.instrument_id AND x.price_date < ?
                )
                """,
                (f"{year:04d}-01-01",),
            )
        }

    def commit_price_history(self, prices: list[HistoryPrice]) -> int:
        """Store month-end closes; a price already stored on the same day is kept.
        Returns the number of prices added."""
        with self.connection:
            before = self.connection.total_changes
            self.connection.executemany(
                "INSERT INTO prices(instrument_id, price_date, price, source, quote_price, "
                "quote_currency) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(instrument_id, price_date) DO NOTHING",
                [
                    (
                        p.instrument_id,
                        p.day.isoformat(),
                        str(p.chf_price),
                        HISTORY_SOURCE,
                        str(p.quote_price),
                        p.currency,
                    )
                    for p in prices
                ],
            )
            return self.connection.total_changes - before

    def price_history(self, instrument_ids: list[str]) -> dict[str, list[tuple[date, Decimal]]]:
        """Every stored CHF price of these instruments, oldest first."""
        history: dict[str, list[tuple[date, Decimal]]] = {i: [] for i in instrument_ids}
        if not instrument_ids:
            return history
        marks = ", ".join("?" for _ in instrument_ids)
        for instrument_id, day, price in self.connection.execute(
            f"SELECT instrument_id, price_date, price FROM prices WHERE instrument_id IN ({marks}) "
            "ORDER BY price_date",
            instrument_ids,
        ):
            history[instrument_id].append((date.fromisoformat(day), Decimal(price)))
        return history

    def set_quote_symbol(self, instrument_id: str, symbol: str | None) -> None:
        with self.connection:
            self.connection.execute(
                "UPDATE instruments SET quote_symbol = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                ((symbol or "").strip().upper() or None, instrument_id),
            )

    def latest_price(self, instrument_id: str) -> tuple[Decimal, date] | None:
        row = self.connection.execute(
            "SELECT price, price_date FROM prices WHERE instrument_id = ? "
            "ORDER BY price_date DESC LIMIT 1",
            (instrument_id,),
        ).fetchone()
        if row is None:
            return None
        return Decimal(row[0]), date.fromisoformat(row[1])

    # --- Positions -----------------------------------------------------------------------

    def instrument_mixes(self) -> dict[str, InstrumentMix]:
        """Each mixed fund's split by asset class, from its factsheet."""
        mixes: dict[str, tuple[date, list[tuple[str, Decimal]]]] = {}
        for instrument_id, asset_class, weight, as_of in self.connection.execute(
            "SELECT instrument_id, asset_class, weight, as_of FROM instrument_mix "
            "ORDER BY instrument_id, CAST(weight AS REAL) DESC"
        ):
            entry = mixes.setdefault(instrument_id, (date.fromisoformat(as_of), []))
            entry[1].append((asset_class, Decimal(weight)))
        return {k: InstrumentMix(as_of, tuple(parts)) for k, (as_of, parts) in mixes.items()}

    def set_instrument_mix(
        self, instrument_id: str, parts: list[tuple[str, Decimal]], as_of: date
    ) -> None:
        """Replace a fund's mix; no parts clears it (the fund counts as its asset class)."""
        names = [c.strip() for c, _ in parts]
        if any(not c for c in names) or len(set(n.lower() for n in names)) != len(names):
            raise RefusedChangeError("Each part needs its own asset class.")
        if any(not 0 < w <= 1 for _, w in parts):
            raise RefusedChangeError("Each share must be above 0 % and at most 100 %.")
        total = sum((w for _, w in parts), Decimal(0))
        if parts and abs(total - 1) > MIX_TOLERANCE:
            raise RefusedChangeError(f"The shares add up to {total * 100:.2f} %, not 100 %.")
        with self.connection:
            self.connection.execute(
                "DELETE FROM instrument_mix WHERE instrument_id = ?", (instrument_id,)
            )
            self.connection.executemany(
                "INSERT INTO instrument_mix (instrument_id, asset_class, weight, as_of) "
                "VALUES (?, ?, ?, ?)",
                [
                    (instrument_id, c, str(w), as_of.isoformat())
                    for c, (_, w) in zip(names, parts, strict=True)
                ],
            )

    def list_positions(self, account_id: str | None = None) -> list[PositionRow]:
        rows = self.connection.execute(
            """
            SELECT p.id, p.account_id, p.instrument_id, i.name, p.asset_class, p.quantity,
                   p.cost_basis_minor, p.target_weight, i.expense_ratio,
                   (SELECT price FROM prices x WHERE x.instrument_id = p.instrument_id
                    ORDER BY price_date DESC LIMIT 1),
                   (SELECT price_date FROM prices x WHERE x.instrument_id = p.instrument_id
                    ORDER BY price_date DESC LIMIT 1),
                   (SELECT quote_price FROM prices x WHERE x.instrument_id = p.instrument_id
                    ORDER BY price_date DESC LIMIT 1),
                   (SELECT quote_currency FROM prices x WHERE x.instrument_id = p.instrument_id
                    ORDER BY price_date DESC LIMIT 1),
                   i.instrument_type
            FROM positions p JOIN instruments i ON i.id = p.instrument_id
            """
            + ("WHERE p.account_id = ? " if account_id else "")
            + "ORDER BY p.asset_class, p.instrument_id",
            (account_id,) if account_id else (),
        ).fetchall()
        return [
            PositionRow(
                id=r[0],
                account_id=r[1],
                instrument_id=r[2],
                name=r[3],
                asset_class=r[4],
                quantity=Decimal(r[5]),
                cost_basis_minor=r[6],
                target_weight=_decimal(r[7]),
                expense_ratio=_decimal(r[8]),
                price=Decimal(1) if r[13] == CASH_TYPE else _decimal(r[9]),
                price_date=date.fromisoformat(r[10]) if r[10] and r[13] != CASH_TYPE else None,
                quote_price=_decimal(r[11]),
                quote_currency=r[12],
            )
            for r in rows
        ]

    def save_position(
        self,
        account_id: str,
        instrument_id: str,
        quantity: Decimal,
        cost_basis_minor: int,
        asset_class: str,
        target_weight: Decimal | None = None,
        name: str | None = None,
    ) -> None:
        """Add or update a position (one per account and instrument)."""
        instrument_id = instrument_id.strip().upper()
        if quantity < 0:
            raise RefusedChangeError("A quantity cannot be negative.")
        if target_weight is not None and not 0 <= target_weight <= 1:
            raise RefusedChangeError("A target weight is between 0 and 1 (e.g. 0.25).")
        if not asset_class.strip():
            raise RefusedChangeError("A position needs an asset class.")
        if not self.connection.execute(
            "SELECT 1 FROM accounts WHERE id = ?", (account_id,)
        ).fetchone():
            raise RefusedChangeError("Unknown account.")
        exists = self.connection.execute(
            "SELECT 1 FROM instruments WHERE id = ?", (instrument_id,)
        ).fetchone()
        if not exists or name:
            self.upsert_instrument(instrument_id, name or instrument_id)
        with self.connection:
            self.connection.execute(
                "INSERT INTO positions(id, account_id, instrument_id, quantity, "
                "cost_basis_minor, asset_class, target_weight) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(account_id, instrument_id) DO UPDATE SET "
                "quantity = excluded.quantity, cost_basis_minor = excluded.cost_basis_minor, "
                "asset_class = excluded.asset_class, target_weight = excluded.target_weight, "
                "updated_at = CURRENT_TIMESTAMP",
                (
                    str(uuid.uuid4()),
                    account_id,
                    instrument_id,
                    str(quantity),
                    cost_basis_minor,
                    asset_class.strip(),
                    None if target_weight is None else str(target_weight),
                ),
            )

    def _position_row(self, position_id: str) -> tuple[Decimal, int, str, str]:
        row = self.connection.execute(
            "SELECT quantity, cost_basis_minor, instrument_id, account_id FROM positions "
            "WHERE id = ?",
            (position_id,),
        ).fetchone()
        if row is None:
            raise RefusedChangeError("Unknown position.")
        return Decimal(row[0]), row[1], row[2], row[3]

    def _record_trade(
        self,
        position_id: str,
        quantity: Decimal,
        cost: int,
        trade: tuple[str, str, date, Decimal, int, int],
        other_account_id: str | None,
    ) -> None:
        """Update the position and record the trade, with its transfer from the paying
        account (buy) or into the receiving account (sell) when one is named."""
        account_id, instrument_id, day, units, cash, cost_change = trade
        transfer_id = None
        if other_account_id and cash:
            kind = "Buy" if cash > 0 else "Sale"
            note = f"{kind} of {abs(units).normalize():f} {instrument_id}"
            source, target = (
                (other_account_id, account_id) if cash > 0 else (account_id, other_account_id)
            )
            transfer_id = self.add_transfer(day, source, target, abs(cash), note)
        with self.connection:
            self.connection.execute(
                "UPDATE positions SET quantity = ?, cost_basis_minor = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (str(quantity), cost, position_id),
            )
            self.connection.execute(
                "INSERT INTO investment_trades(id, account_id, instrument_id, trade_date, units, "
                "cash_minor, cost_basis_change_minor, transfer_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(uuid.uuid4()),
                    account_id,
                    instrument_id,
                    day.isoformat(),
                    str(units),
                    cash,
                    cost_change,
                    transfer_id,
                ),
            )

    def buy_units(
        self,
        position_id: str,
        units: Decimal,
        cost_minor: int,
        day: date | None = None,
        paid_from: str | None = None,
    ) -> None:
        """Add bought units and what they cost (CHF, fees included) to the cost basis, and
        record the money put in (with a transfer from ``paid_from``, if given)."""
        if units <= 0 or cost_minor < 0:
            raise RefusedChangeError("A purchase needs a positive number of units and a cost.")
        quantity, cost, instrument_id, account_id = self._position_row(position_id)
        trade = (account_id, instrument_id, day or date.today(), units, cost_minor, cost_minor)
        self._record_trade(position_id, quantity + units, cost + cost_minor, trade, paid_from)

    def sell_units(
        self,
        position_id: str,
        units: Decimal,
        proceeds_minor: int,
        day: date | None = None,
        paid_into: str | None = None,
    ) -> int:
        """Remove sold units, the cost basis pro rata (average cost), and record the money
        taken out (CHF received, after fees; with a transfer into ``paid_into``, if given).
        Returns the cost basis removed, in centimes."""
        quantity, cost, instrument_id, account_id = self._position_row(position_id)
        if units <= 0 or proceeds_minor < 0:
            raise RefusedChangeError("A sale needs a positive number of units and proceeds.")
        if units > quantity:
            raise RefusedChangeError(f"Only {quantity.normalize():f} {instrument_id} held.")
        removed = int(cost if units == quantity else round(Decimal(cost) * units / quantity))
        trade = (account_id, instrument_id, day or date.today(), -units, -proceeds_minor, -removed)
        self._record_trade(position_id, quantity - units, cost - removed, trade, paid_into)
        return removed

    def list_trades(self, account_id: str | None = None) -> list[Trade]:
        rows = self.connection.execute(
            "SELECT id, account_id, instrument_id, trade_date, units, cash_minor, "
            "cost_basis_change_minor, import_batch_id FROM investment_trades "
            + ("WHERE account_id = ? " if account_id else "")
            + "ORDER BY trade_date, created_at",
            (account_id,) if account_id else (),
        ).fetchall()
        return [
            Trade(r[0], r[1], r[2], date.fromisoformat(r[3]), Decimal(r[4]), r[5], r[6], bool(r[7]))
            for r in rows
        ]

    def undo_trade(self, trade_id: str) -> None:
        """Reverse a recorded trade on its position and delete it, with its transfer. A
        trade from a transaction list left the position as it was: it is only deleted."""
        imported = self.connection.execute(
            "SELECT 1 FROM investment_trades WHERE id = ? AND import_batch_id IS NOT NULL",
            (trade_id,),
        ).fetchone()
        if imported:
            with self.connection:
                self.connection.execute("DELETE FROM investment_trades WHERE id = ?", (trade_id,))
            return
        row = self.connection.execute(
            "SELECT t.units, t.cost_basis_change_minor, p.id, p.quantity, p.cost_basis_minor, "
            "t.transfer_id "
            "FROM investment_trades t JOIN positions p "
            "ON p.account_id = t.account_id AND p.instrument_id = t.instrument_id "
            "WHERE t.id = ?",
            (trade_id,),
        ).fetchone()
        if row is None:
            raise RefusedChangeError("This trade's position no longer exists.")
        units, cost_change, position_id = Decimal(row[0]), row[1], row[2]
        quantity, cost = Decimal(row[3]) - units, row[4] - cost_change
        if quantity < 0 or cost < 0:
            raise RefusedChangeError("Undo the later trades of this position first.")
        with self.connection:
            self.connection.execute(
                "UPDATE positions SET quantity = ?, cost_basis_minor = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (str(quantity), cost, position_id),
            )
            self.connection.execute("DELETE FROM investment_trades WHERE id = ?", (trade_id,))
            if row[5]:
                self.connection.execute("DELETE FROM transfers WHERE id = ?", (row[5],))

    def outside_trades(self) -> list[tuple[str, date, int]]:
        """(account, date, cash) of the trades not paid from or into an own account."""
        rows = self.connection.execute(
            "SELECT account_id, trade_date, cash_minor FROM investment_trades "
            "WHERE transfer_id IS NULL ORDER BY trade_date"
        ).fetchall()
        return [(r[0], date.fromisoformat(r[1]), r[2]) for r in rows]

    def trades_tracked_from(self) -> date | None:
        value = self.get_setting(TRADES_TRACKED_KEY)
        return date.fromisoformat(value) if value else None

    def delete_position(self, position_id: str) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM positions WHERE id = ?", (position_id,))

    def commit_investments(
        self, account_id: str, staged: InvestmentsImport, as_of: date
    ) -> tuple[str, int]:
        """Replace the account's positions with the sheet's; prices dated ``as_of``.
        Returns (backup path, positions written)."""
        if staged.errors:
            raise RefusedChangeError(
                f"{len(staged.errors)} error(s) on the Investments sheet; nothing was written."
            )
        if not self.connection.execute(
            "SELECT 1 FROM accounts WHERE id = ?", (account_id,)
        ).fetchone():
            raise RefusedChangeError("Choose the account that holds these positions.")
        backup = str(self.database.backup("pre-investments-import"))
        batch_id = str(uuid.uuid4())
        with self.connection:
            self.connection.execute(
                "INSERT INTO import_batches(id, source_file, source_kind, row_count, status, "
                "account_id, source_format) VALUES (?, ?, 'workbook', ?, 'committed', ?, "
                "'investments')",
                (batch_id, staged.source_file, len(staged.positions), account_id),
            )
            self.connection.execute("DELETE FROM positions WHERE account_id = ?", (account_id,))
        for p in staged.positions:
            self.upsert_instrument(
                p.instrument_id, p.name, p.instrument_type, p.listing_currency, p.expense_ratio
            )
            self.save_position(
                account_id,
                p.instrument_id,
                p.quantity,
                p.cost_basis_minor,
                p.asset_class,
                p.target_weight,
            )
            if p.quantity:
                self.set_price(p.instrument_id, as_of, p.price, "workbook")
        with self.connection:
            self.connection.execute(
                "UPDATE positions SET import_batch_id = ? WHERE account_id = ?",
                (batch_id, account_id),
            )
        return backup, len(staged.positions)

    # --- UBS positions export and allocation rules --------------------------------------

    def instrument_keys(self) -> list[tuple[str, str | None, str | None]]:
        """(id, ISIN, Yahoo symbol) of every instrument."""
        rows = self.connection.execute("SELECT id, isin, quote_symbol FROM instruments")
        return [(r[0], r[1], r[2]) for r in rows.fetchall()]

    def ubs_portfolio_account(self, number: str) -> str | None:
        return self.get_setting(UBS_PORTFOLIO_KEY + number)

    def ubs_export_dates(self) -> dict[str, date]:
        """The date of each account's latest UBS positions export."""
        rows = self.connection.execute(
            "SELECT account_id, MAX(period_end) FROM import_batches "
            "WHERE source_format = ? AND account_id IS NOT NULL GROUP BY account_id",
            (UBS_FORMAT,),
        ).fetchall()
        return {r[0]: date.fromisoformat(r[1]) for r in rows if r[1]}

    def commit_ubs_export(
        self,
        source_file: str,
        imports: list[tuple[str, UbsPortfolio, dict[str, str]]],
        symbols: dict[str, str],
        classes: dict[str, str],
    ) -> tuple[str, int]:
        """Set the units and cost of each account's positions to the export's.

        ``imports``: (account, portfolio, ISIN -> the instrument it matches; an ISIN not
        matched becomes a new instrument named by its ISIN). ``symbols``: Yahoo symbols
        found by ISIN; ``classes``: asset classes of new positions. A position of the
        account that the export does not list keeps its rule weight with 0 units; the fund
        account's cash becomes the account's cash position. The export's price is stored
        on its date unless a price of that day is already there. Allocation rules and asset
        classes of known positions are kept. Returns (backup path, positions written)."""
        known = {r[0] for r in self.connection.execute("SELECT id FROM accounts").fetchall()}
        for account_id, portfolio, _ in imports:
            if account_id not in known:
                raise RefusedChangeError(f"Choose the account of portfolio {portfolio.number}.")
        if len({a for a, _, _ in imports}) != len(imports):
            raise RefusedChangeError("Two portfolios cannot go into the same account.")
        backup = str(self.database.backup("pre-ubs-positions-import"))
        written = 0
        with self.connection:
            self.connection.execute(
                "INSERT OR IGNORE INTO instruments(id, name, instrument_type) VALUES (?, ?, ?)",
                (CASH_ID, "Cash in the account", CASH_TYPE),
            )
            for account_id, portfolio, matches in imports:
                held = {
                    r[0]: r[1]
                    for r in self.connection.execute(
                        "SELECT instrument_id, asset_class FROM positions WHERE account_id = ?",
                        (account_id,),
                    ).fetchall()
                }
                listed: set[str] = set()
                for h in portfolio.holdings:
                    instrument_id = matches.get(h.isin) or h.isin
                    listed.add(instrument_id)
                    self.connection.execute(
                        "INSERT INTO instruments(id, name, instrument_type, listing_currency) "
                        "VALUES (?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
                        (instrument_id, h.name, "ETF" if "ETF" in h.name else "Fund", h.currency),
                    )
                    self.connection.execute(
                        "UPDATE instruments SET isin = ?, "
                        "quote_symbol = COALESCE(quote_symbol, ?), "
                        "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (h.isin, symbols.get(h.isin), instrument_id),
                    )
                    asset_class = held.get(instrument_id) or classes.get(h.isin) or "Stocks"
                    self.connection.execute(
                        "INSERT INTO positions(id, account_id, instrument_id, quantity, "
                        "cost_basis_minor, asset_class) VALUES (?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(account_id, instrument_id) DO UPDATE SET "
                        "quantity = excluded.quantity, "
                        "cost_basis_minor = excluded.cost_basis_minor, "
                        "updated_at = CURRENT_TIMESTAMP",
                        (
                            str(uuid.uuid4()),
                            account_id,
                            instrument_id,
                            str(h.units),
                            h.cost_minor if h.cost_minor is not None else h.value_minor,
                            asset_class,
                        ),
                    )
                    price = h.chf_price
                    if price is not None and h.price_date is not None:
                        self.connection.execute(
                            "INSERT INTO prices(instrument_id, price_date, price, source, "
                            "quote_price, quote_currency) VALUES (?, ?, ?, ?, ?, ?) "
                            "ON CONFLICT(instrument_id, price_date) DO NOTHING",
                            (
                                instrument_id,
                                h.price_date.isoformat(),
                                str(price),
                                UBS_FORMAT,
                                None if h.price is None else str(h.price),
                                h.currency,
                            ),
                        )
                    written += 1
                cash = from_minor(portfolio.cash_minor)
                if portfolio.cash_minor or CASH_ID in held:
                    self.connection.execute(
                        "INSERT INTO positions(id, account_id, instrument_id, quantity, "
                        "cost_basis_minor, asset_class) VALUES (?, ?, ?, ?, ?, 'Cash') "
                        "ON CONFLICT(account_id, instrument_id) DO UPDATE SET "
                        "quantity = excluded.quantity, "
                        "cost_basis_minor = excluded.cost_basis_minor, "
                        "updated_at = CURRENT_TIMESTAMP",
                        (str(uuid.uuid4()), account_id, CASH_ID, str(cash), portfolio.cash_minor),
                    )
                listed.add(CASH_ID)
                for instrument_id in held.keys() - listed:
                    self.connection.execute(
                        "UPDATE positions SET quantity = '0', cost_basis_minor = 0, "
                        "updated_at = CURRENT_TIMESTAMP "
                        "WHERE account_id = ? AND instrument_id = ?",
                        (account_id, instrument_id),
                    )
                as_of = portfolio.as_of
                self.connection.execute(
                    "INSERT INTO import_batches(id, source_file, source_kind, row_count, "
                    "status, account_id, source_format, period_end) "
                    "VALUES (?, ?, 'csv', ?, 'committed', ?, ?, ?)",
                    (
                        str(uuid.uuid4()),
                        source_file,
                        len(portfolio.holdings),
                        account_id,
                        UBS_FORMAT,
                        as_of.isoformat() if as_of else date.today().isoformat(),
                    ),
                )
                self.connection.execute(
                    "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) "
                    "DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP",
                    (UBS_PORTFOLIO_KEY + portfolio.number, account_id),
                )
        return backup, written

    def money_in_modes(self) -> dict[str, str]:
        """The accounts whose way of investing money put in was chosen: account -> mode."""
        rows = self.connection.execute(
            "SELECT key, value FROM settings WHERE key LIKE ?", (MONEY_IN_KEY + "%",)
        ).fetchall()
        return {r[0][len(MONEY_IN_KEY) :]: r[1] for r in rows}

    def set_money_in_mode(self, account_id: str, mode: str) -> None:
        if mode not in (BY_HAND, BY_RULE):
            raise RefusedChangeError(f"Unknown way of investing: {mode!r}.")
        self.set_setting(MONEY_IN_KEY + account_id, mode)

    def set_rule(self, account_id: str, weights: dict[str, Decimal | None]) -> None:
        """Set the account's allocation rule: each position's share of new money (its target
        weight). The shares given add up to 100 %, or none is given (no rule)."""
        given = [w for w in weights.values() if w is not None]
        if any(not 0 <= w <= 1 for w in given):
            raise RefusedChangeError("A share is between 0 % and 100 %.")
        if given and abs(sum(given) - 1) > Decimal("0.0001"):
            raise RefusedChangeError(f"The shares add up to {sum(given) * 100:.2f} %, not 100 %.")
        with self.connection:
            for instrument_id, weight in weights.items():
                self.connection.execute(
                    "UPDATE positions SET target_weight = ?, updated_at = CURRENT_TIMESTAMP "
                    "WHERE account_id = ? AND instrument_id = ?",
                    (None if not weight else str(weight), account_id, instrument_id),
                )

    def invest_by_rule(
        self, account_id: str, amount_minor: int, day: date, paid_from: str | None
    ) -> tuple[list[tuple[str, Decimal, int]], int]:
        """Buy the account's rule funds with ``amount_minor`` at their latest prices (a buy,
        with its transfer from ``paid_from``, per fund); what whole units leave goes to the
        account's cash. Returns ((instrument, units, cost) per fund, cash kept)."""
        positions = [
            p for p in self.list_positions(account_id) if p.target_weight and p.instrument_id
        ]
        types = {
            r[0]: (r[1] or "").upper()
            for r in self.connection.execute(
                "SELECT id, instrument_type FROM instruments"
            ).fetchall()
        }
        rule = [
            (
                p.instrument_id,
                p.target_weight or Decimal(0),
                p.price or Decimal(0),
                types.get(p.instrument_id, "") in WHOLE_UNIT_TYPES,
            )
            for p in positions
        ]
        try:
            parts, cash = split_by_rule(amount_minor, rule)
        except ValueError as error:
            raise RefusedChangeError(str(error)) from None
        by_instrument = {p.instrument_id: p for p in positions}
        for part in parts:
            self.buy_units(
                by_instrument[part.instrument_id].id, part.units, part.cost_minor, day, paid_from
            )
        if cash:
            existing = self.connection.execute(
                "SELECT id FROM positions WHERE account_id = ? AND instrument_id = ?",
                (account_id, CASH_ID),
            ).fetchone()
            if existing is None:
                with self.connection:
                    self.connection.execute(
                        "INSERT OR IGNORE INTO instruments(id, name, instrument_type) "
                        "VALUES (?, ?, ?)",
                        (CASH_ID, "Cash in the account", CASH_TYPE),
                    )
                    position_id = str(uuid.uuid4())
                    self.connection.execute(
                        "INSERT INTO positions(id, account_id, instrument_id, quantity, "
                        "cost_basis_minor, asset_class) VALUES (?, ?, ?, '0', 0, 'Cash')",
                        (position_id, account_id, CASH_ID),
                    )
            else:
                position_id = existing[0]
            self.buy_units(position_id, from_minor(cash), cash, day, paid_from)
        return [(p.instrument_id, p.units, p.cost_minor) for p in parts], cash

    # --- Equity plan ---------------------------------------------------------------------

    def equity_plan(self) -> tuple[list[EquityPlanPurchase], list[EquityPlanAward]]:
        purchases = [
            EquityPlanPurchase(
                id=r[0],
                account_id=r[1],
                instrument_id=r[2],
                plan_year=r[3],
                purchase_date=date.fromisoformat(r[4]),
                quantity=r[5],
                price=Decimal(r[6]),
                restriction_date=date.fromisoformat(r[7]),
                outstanding_quantity=r[8],
            )
            for r in self.connection.execute(
                "SELECT id, account_id, instrument_id, plan_year, purchase_date, quantity, "
                "price, restriction_date, outstanding_quantity FROM equity_plan_purchases "
                "ORDER BY purchase_date"
            )
        ]
        awards = [
            EquityPlanAward(
                id=r[0],
                account_id=r[1],
                instrument_id=r[2],
                plan_year=r[3],
                kind=AwardKind(r[4]),
                quantity=Decimal(r[5]),
                outstanding_quantity=Decimal(r[6]),
                grant_date=date.fromisoformat(r[7]),
                vest_date=date.fromisoformat(r[8]),
                status=AwardStatus(r[9]),
                purchase_id=r[10],
            )
            for r in self.connection.execute(
                "SELECT id, account_id, instrument_id, plan_year, kind, quantity, "
                "outstanding_quantity, grant_date, vest_date, status, purchase_id "
                "FROM equity_plan_awards ORDER BY grant_date"
            )
        ]
        return purchases, awards

    def commit_equity_plan(
        self,
        account_id: str,
        staged: EquityImport,
        balance: tuple[date, int, str] | None = None,
    ) -> str:
        """Replace the equity plan with the export (the export is the full history).

        ``balance`` (day, amount, note) records the value of the shares held as the account's
        balance. The export's market price is stored only if no price on or after the export
        date exists: the share price comes from Yahoo, the portal price is the fallback.
        Returns the backup path."""
        if staged.errors:
            raise RefusedChangeError(
                f"{len(staged.errors)} error(s) in the export; nothing was written."
            )
        if not self.connection.execute(
            "SELECT 1 FROM accounts WHERE id = ?", (account_id,)
        ).fetchone():
            raise RefusedChangeError("Choose the account that holds the purchased shares.")
        backup = str(self.database.backup("pre-equity-import"))
        self.upsert_instrument(INSTRUMENT_ID, INSTRUMENT_NAME, "Stock", "CHF")
        batch_id = str(uuid.uuid4())
        conn = self.connection
        with conn:
            conn.execute(
                "INSERT INTO import_batches(id, source_file, source_kind, row_count, status, "
                "account_id, source_format) VALUES (?, ?, 'csv', ?, 'committed', ?, "
                "'ubs_equity_plan')",
                (
                    batch_id,
                    staged.source_file,
                    len(staged.purchases) + len(staged.awards),
                    account_id,
                ),
            )
            conn.execute("DELETE FROM equity_plan_awards")
            conn.execute("DELETE FROM equity_plan_purchases")
            conn.executemany(
                "INSERT INTO equity_plan_purchases(id, account_id, instrument_id, plan_year, "
                "purchase_date, quantity, price, restriction_date, outstanding_quantity, "
                "import_batch_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        p.id,
                        account_id,
                        INSTRUMENT_ID,
                        p.plan_year,
                        p.purchase_date.isoformat(),
                        p.quantity,
                        str(p.price),
                        p.restriction_date.isoformat(),
                        p.outstanding_quantity,
                        batch_id,
                    )
                    for p in staged.purchases
                ],
            )
            conn.executemany(
                "INSERT INTO equity_plan_awards(id, account_id, instrument_id, plan_year, kind, "
                "purchase_id, quantity, outstanding_quantity, grant_date, vest_date, status, "
                "import_batch_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        a.id,
                        account_id,
                        INSTRUMENT_ID,
                        a.plan_year,
                        a.kind.value,
                        a.purchase_id,
                        str(a.quantity),
                        str(a.outstanding_quantity),
                        a.grant_date.isoformat(),
                        a.vest_date.isoformat(),
                        a.status.value,
                        batch_id,
                    )
                    for a in staged.awards
                ],
            )
        exported = staged.export_date or date.today()
        newer = self.connection.execute(
            "SELECT 1 FROM prices WHERE instrument_id = ? AND price_date >= ?",
            (INSTRUMENT_ID, exported.isoformat()),
        ).fetchone()
        if staged.market_price is not None and not newer:
            self.set_price(INSTRUMENT_ID, exported, staged.market_price, "portal")
        if balance is not None:
            day, amount, note = balance
            self.set_balance(day, account_id, amount, note)
        return backup

    def equity_account_id(self) -> str | None:
        row = self.connection.execute(
            "SELECT account_id FROM equity_plan_purchases LIMIT 1"
        ).fetchone()
        return row[0] if row else None

    # --- Equity plan sales ---------------------------------------------------------------

    def equity_sales(self) -> list[EquityPlanSale]:
        lots: dict[str, list[EquityPlanSaleLot]] = {}
        for r in self.connection.execute(
            "SELECT l.sale_id, s.sale_date, l.plan_year, l.source, l.grant_date, l.quantity, "
            "s.price, l.net_minor FROM equity_plan_sale_lots l "
            "JOIN equity_plan_sales s ON s.id = l.sale_id ORDER BY l.sale_id, l.line"
        ):
            lots.setdefault(r[0], []).append(
                EquityPlanSaleLot(
                    sale_id=r[0],
                    sale_date=date.fromisoformat(r[1]),
                    plan_year=r[2],
                    source=LotSource(r[3]),
                    grant_date=date.fromisoformat(r[4]),
                    quantity=r[5],
                    price=Decimal(r[6]),
                    net_minor=r[7],
                )
            )
        return [
            EquityPlanSale(
                id=r[0],
                transaction_ref=r[1],
                sale_date=date.fromisoformat(r[2]),
                quantity=r[3],
                price=Decimal(r[4]),
                proceeds_minor=r[5],
                fees_minor=r[6],
                net_minor=r[7],
                lots=tuple(lots.get(r[0], ())),
            )
            for r in self.connection.execute(
                "SELECT id, transaction_ref, sale_date, quantity, price, proceeds_minor, "
                "fees_minor, net_minor FROM equity_plan_sales ORDER BY sale_date"
            )
        ]

    def equity_sold_quantities(self) -> dict[tuple[int, LotSource], int]:
        """Shares already sold per (plan year, source), for ``allocate_lots``."""
        return {
            (r[0], LotSource(r[1])): r[2]
            for r in self.connection.execute(
                "SELECT plan_year, source, SUM(quantity) FROM equity_plan_sale_lots "
                "GROUP BY plan_year, source"
            )
        }

    def commit_equity_sale(self, account_id: str, sale: SaleConfirmation) -> str:
        """Store one confirmation of sale (lots already allocated). Returns the backup path."""
        if sale.errors:
            raise RefusedChangeError(f"{len(sale.errors)} error(s) in the confirmation.")
        if not sale.lots or sum(lot.quantity for lot in sale.lots) != sale.quantity:
            raise RefusedChangeError("The lots are not traced to the plan; nothing was written.")
        if sale.sale_date is None:
            raise RefusedChangeError("The confirmation has no execution date.")
        if sale.instrument_id not in ("", INSTRUMENT_ID):
            raise RefusedChangeError(f"Not a sale of {INSTRUMENT_ID}: {sale.instrument_id}.")
        if self.connection.execute(
            "SELECT 1 FROM equity_plan_sales WHERE transaction_ref = ?", (sale.transaction_ref,)
        ).fetchone():
            raise RefusedChangeError(f"Sale {sale.transaction_ref} is already imported.")
        if not self.connection.execute(
            "SELECT 1 FROM accounts WHERE id = ?", (account_id,)
        ).fetchone():
            raise RefusedChangeError("Choose the account the shares were sold from.")
        backup = str(self.database.backup("pre-equity-sale-import"))
        self.upsert_instrument(INSTRUMENT_ID, INSTRUMENT_NAME, "Stock", "CHF")
        conn = self.connection
        with conn:
            conn.execute(
                "INSERT INTO equity_plan_sales(id, account_id, instrument_id, transaction_ref, "
                "sale_date, settlement_date, quantity, price, proceeds_minor, fees_minor, "
                "net_minor) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    sale.id,
                    account_id,
                    INSTRUMENT_ID,
                    sale.transaction_ref,
                    sale.sale_date.isoformat(),
                    sale.settlement_date.isoformat() if sale.settlement_date else None,
                    sale.quantity,
                    str(sale.price),
                    sale.proceeds_minor,
                    sale.fees_minor,
                    sale.net_minor,
                ),
            )
            conn.executemany(
                "INSERT INTO equity_plan_sale_lots(sale_id, line, plan_year, source, "
                "grant_date, quantity, net_minor) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        sale.id,
                        lot.line,
                        lot.plan_year,
                        lot.source.value,
                        lot.grant_date.isoformat(),
                        lot.quantity,
                        lot.net_minor,
                    )
                    for lot in sale.lots
                ],
            )
        return backup

    def delete_equity_sale(self, sale_id: str) -> str:
        backup = str(self.database.backup("pre-equity-sale-delete"))
        with self.connection:
            self.connection.execute("DELETE FROM equity_plan_sales WHERE id = ?", (sale_id,))
        return backup
