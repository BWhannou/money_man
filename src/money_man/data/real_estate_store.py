"""Storage for real-estate holdings, loan terms, and exchange rates.

``Repository`` inherits these methods. An exchange rate is the price of the instrument
``<currency>CHF`` (e.g. ``EURCHF``): CHF per unit of the currency, dated, in ``prices``.
"""

import sqlite3
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from ..engine.loan import LoanTerms
from ..engine.real_estate import Holding, Loan
from .database import Database
from .errors import RefusedChangeError


def fx_instrument(currency: str) -> str:
    return f"{currency.strip().upper()}CHF"


def _optional(text: str | None) -> Decimal | None:
    return None if text in (None, "") else Decimal(text)


def _day(text: str | None) -> date | None:
    return date.fromisoformat(text) if text else None


class RealEstateMixin:
    database: Database
    connection: sqlite3.Connection

    if TYPE_CHECKING:  # provided by PortfolioMixin

        def upsert_instrument(
            self,
            instrument_id: str,
            name: str,
            instrument_type: str | None = None,
            listing_currency: str | None = None,
        ) -> None: ...

        def set_price(
            self, instrument_id: str, day: date, price: Decimal, source: str = "manual"
        ) -> None: ...

        def latest_price(self, instrument_id: str) -> tuple[Decimal, date] | None: ...

    # --- Exchange rates ------------------------------------------------------------------

    def fx_rate(self, currency: str) -> tuple[Decimal, date | None] | None:
        if currency.upper() == "CHF":
            return Decimal(1), None
        return self.latest_price(fx_instrument(currency))

    def set_fx_rate(self, currency: str, day: date, rate: Decimal, source: str = "manual") -> None:
        if currency.upper() == "CHF":
            raise RefusedChangeError("CHF needs no exchange rate.")
        if rate <= 0:
            raise RefusedChangeError("An exchange rate must be positive.")
        instrument = fx_instrument(currency)
        self.upsert_instrument(instrument, f"{currency.upper()}/CHF exchange rate", "FX", "CHF")
        self.set_price(instrument, day, rate, source)

    # --- Holdings ------------------------------------------------------------------------

    def real_estate_holdings(self) -> list[Holding]:
        return [
            Holding(
                account_id=r[0],
                name=r[1],
                units=Decimal(r[2]),
                unit_value=Decimal(r[3]),
                currency=r[4],
                haircut=Decimal(r[5]),
                value_date=_day(r[6]),
                purchase_unit_price=_optional(r[7]),
                purchase_date=_day(r[8]),
                loan_account_id=r[9],
            )
            for r in self.connection.execute(
                "SELECT h.account_id, h.name, h.units, h.unit_value, h.currency, h.haircut, "
                "h.value_date, h.purchase_unit_price, h.purchase_date, h.loan_account_id "
                "FROM real_estate_holdings h JOIN accounts a ON a.id = h.account_id "
                "ORDER BY a.sort_order, a.name"
            )
        ]

    def save_holding(self, holding: Holding) -> None:
        self._require_account(holding.account_id)
        if holding.loan_account_id:
            self._require_account(holding.loan_account_id)
        with self.connection:
            self.connection.execute(
                "INSERT INTO real_estate_holdings(account_id, name, units, unit_value, currency, "
                "haircut, value_date, purchase_unit_price, purchase_date, loan_account_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(account_id) DO UPDATE SET "
                "name = excluded.name, units = excluded.units, unit_value = excluded.unit_value, "
                "currency = excluded.currency, haircut = excluded.haircut, "
                "value_date = excluded.value_date, "
                "purchase_unit_price = excluded.purchase_unit_price, "
                "purchase_date = excluded.purchase_date, "
                "loan_account_id = excluded.loan_account_id, updated_at = CURRENT_TIMESTAMP",
                (
                    holding.account_id,
                    holding.name.strip(),
                    str(holding.units),
                    str(holding.unit_value),
                    holding.currency.upper(),
                    str(holding.haircut),
                    holding.value_date.isoformat() if holding.value_date else None,
                    None
                    if holding.purchase_unit_price is None
                    else str(holding.purchase_unit_price),
                    holding.purchase_date.isoformat() if holding.purchase_date else None,
                    holding.loan_account_id,
                ),
            )

    def delete_holding(self, account_id: str) -> None:
        with self.connection:
            self.connection.execute(
                "DELETE FROM real_estate_holdings WHERE account_id = ?", (account_id,)
            )

    # --- Loans ---------------------------------------------------------------------------

    def loans(self) -> list[Loan]:
        return [
            Loan(
                account_id=r[0],
                currency=r[1],
                terms=LoanTerms(
                    principal=Decimal(r[2]),
                    annual_rate=Decimal(r[3]),
                    term_months=r[4],
                    deferral_months=r[5],
                    start_date=date.fromisoformat(r[6]),
                    monthly_insurance=Decimal(r[7]),
                ),
            )
            for r in self.connection.execute(
                "SELECT account_id, currency, principal, annual_rate, term_months, "
                "deferral_months, start_date, monthly_insurance FROM loans"
            )
        ]

    def save_loan(self, loan: Loan) -> None:
        self._require_account(loan.account_id)
        t = loan.terms
        with self.connection:
            self.connection.execute(
                "INSERT INTO loans(account_id, currency, principal, annual_rate, term_months, "
                "deferral_months, start_date, monthly_insurance) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(account_id) DO UPDATE SET currency = excluded.currency, "
                "principal = excluded.principal, annual_rate = excluded.annual_rate, "
                "term_months = excluded.term_months, deferral_months = excluded.deferral_months, "
                "start_date = excluded.start_date, monthly_insurance = excluded.monthly_insurance, "
                "updated_at = CURRENT_TIMESTAMP",
                (
                    loan.account_id,
                    loan.currency.upper(),
                    str(t.principal),
                    str(t.annual_rate),
                    t.term_months,
                    t.deferral_months,
                    t.start_date.isoformat(),
                    str(t.monthly_insurance),
                ),
            )

    def delete_loan(self, account_id: str) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM loans WHERE account_id = ?", (account_id,))

    def commit_real_estate(
        self,
        holding: Holding,
        loan: Loan | None,
        rate: tuple[date, Decimal] | None,
    ) -> str:
        """Save an imported holding, its loan and the exchange rate. Returns the backup path."""
        self._require_account(holding.account_id)
        if loan:
            self._require_account(loan.account_id)
        backup = str(self.database.backup("pre-real-estate-import"))
        if rate is not None:
            self.set_fx_rate(holding.currency, rate[0], rate[1], "workbook")
        if loan:
            self.save_loan(loan)
        self.save_holding(holding)
        return backup

    def _require_account(self, account_id: str) -> None:
        if not self.connection.execute(
            "SELECT 1 FROM accounts WHERE id = ?", (account_id,)
        ).fetchone():
            raise RefusedChangeError("Unknown account.")
