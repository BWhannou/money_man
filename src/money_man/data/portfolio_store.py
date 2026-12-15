"""Storage for instruments, positions, prices, the equity plan, and settings (Phase 4).

``Repository`` inherits these methods. Quantities and prices are decimal strings; a price is
CHF per unit.
"""

import sqlite3
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING

from ..engine.portfolio import PositionRow
from ..models.equity_plan import (
    AwardKind,
    AwardStatus,
    EquityPlanAward,
    EquityPlanPurchase,
    EquityPlanSale,
    EquityPlanSaleLot,
    LotSource,
)
from .database import Database
from .equity_import import INSTRUMENT_ID, INSTRUMENT_NAME, EquityImport
from .equity_sale_import import SaleConfirmation
from .errors import RefusedChangeError
from .investments_import import InvestmentsImport

WITHHOLDING_KEY = "equity_plan.withholding_rate"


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

    def list_positions(self, account_id: str | None = None) -> list[PositionRow]:
        rows = self.connection.execute(
            """
            SELECT p.id, p.account_id, p.instrument_id, i.name, p.asset_class, p.quantity,
                   p.cost_basis_minor, p.target_weight, i.expense_ratio,
                   (SELECT price FROM prices x WHERE x.instrument_id = p.instrument_id
                    ORDER BY price_date DESC LIMIT 1),
                   (SELECT price_date FROM prices x WHERE x.instrument_id = p.instrument_id
                    ORDER BY price_date DESC LIMIT 1)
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
                price=_decimal(r[9]),
                price_date=date.fromisoformat(r[10]) if r[10] else None,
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
        self, account_id: str, staged: EquityImport, balance_day: date | None = None
    ) -> str:
        """Replace the equity plan with the export (the export is the full history).

        With ``balance_day``, also record the value of the shares held (outstanding plus
        available shares at the export's market price) as the account's balance on that day.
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
        if staged.market_price is not None:
            self.set_price(
                INSTRUMENT_ID, staged.export_date or date.today(), staged.market_price, "portal"
            )
        value = staged.held_value_minor
        if balance_day is not None and value is not None:
            self.set_balance(
                balance_day,
                account_id,
                value,
                f"Portal export of {staged.export_date}: {staged.held_shares.normalize():f} "
                f"shares at CHF {staged.market_price}",
            )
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
