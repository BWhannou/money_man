"""Read the real-estate operation from the workbook.

- "Amortization" sheet: the loan assumptions in columns A/B (loan amount, annual interest rate,
  total term, deferral period, monthly loan insurance) and the first schedule date (the row
  after the "Month" header).
- "Balance sheet" sheet: the SCPI inputs, each value next to its label ("Haircut ...",
  "Valeur de retrait", "Number of shares"), the row whose loan cell refers to the
  Amortization sheet (asset name in column A, loan name left of the loan cell), and the
  linked EUR/CHF rate.

The haircut cell holds the multiplier (0.945); the stored haircut is 1 - multiplier (5.5 %).
"""

import warnings
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from ..engine.loan import LoanTerms, status
from ..models.money import amount_text, round_to_minor
from .investments_import import _number, linked_rate

SHEET = "Amortization"


@dataclass
class RealEstateImport:
    source_file: str
    asset_name: str = ""
    loan_name: str = ""
    currency: str = "EUR"
    units: Decimal | None = None
    unit_value: Decimal | None = None
    haircut: Decimal | None = None
    terms: LoanTerms | None = None
    rate: Decimal | None = None  # CHF per unit of currency
    workbook_asset_minor: int | None = None  # the balance sheet's CHF values, for checking
    workbook_loan_minor: int | None = None
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def value(self) -> Decimal | None:
        if self.units is None or self.unit_value is None or self.haircut is None:
            return None
        return self.units * self.unit_value * (1 - self.haircut)


def _label(value: Any) -> str:
    return str(value).strip().lower() if isinstance(value, str) else ""


def _find(rows: list[tuple], prefix: str) -> Any:
    """The value right of the first cell whose text starts with ``prefix``."""
    for row in rows:
        for index, cell in enumerate(row[:-1]):
            if _label(cell).startswith(prefix):
                return row[index + 1]
    return None


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None


def parse_real_estate(
    amortization: list[tuple],
    balance_values: list[tuple],
    balance_formulas: list[tuple],
    rate: Decimal | None,
    source_file: str = "",
    on: date | None = None,
) -> RealEstateImport:
    staged = RealEstateImport(source_file=source_file, rate=rate)

    amount_label = next(
        (_label(c) for row in amortization for c in row if _label(c).startswith("loan amount")),
        "",
    )
    staged.currency = "EUR" if "€" in amount_label or "eur" in amount_label else "CHF"
    numbers = {
        key: _number(_find(amortization, prefix))
        for key, prefix in (
            ("principal", "loan amount"),
            ("rate", "annual interest rate"),
            ("term", "total term"),
            ("deferral", "deferral period"),
            ("insurance", "monthly loan insurance"),
        )
    }
    start = None
    for index, row in enumerate(amortization):
        if row and _label(row[0]) == "month" and index + 1 < len(amortization):
            following = amortization[index + 1]
            start = _as_date(following[1]) if len(following) > 1 else None
            break
    missing = [k for k, v in numbers.items() if v is None and k != "insurance"]
    if missing or start is None:
        staged.errors.append(
            "Loan assumptions not found on the Amortization sheet: "
            + ", ".join(missing + ([] if start else ["start date"]))
        )
    else:
        try:
            staged.terms = LoanTerms(
                principal=numbers["principal"],  # type: ignore[arg-type]
                annual_rate=numbers["rate"],  # type: ignore[arg-type]
                term_months=int(numbers["term"]),  # type: ignore[arg-type]
                deferral_months=int(numbers["deferral"]),  # type: ignore[arg-type]
                start_date=start,
                monthly_insurance=numbers["insurance"] or Decimal(0),
            )
        except ValueError as error:
            staged.errors.append(f"Loan assumptions: {error}.")

    multiplier = _number(_find(balance_values, "haircut"))
    staged.units = _number(_find(balance_values, "number of shares"))
    staged.unit_value = _number(_find(balance_values, "valeur de retrait"))
    if multiplier is not None:
        staged.haircut = 1 - multiplier if multiplier > Decimal("0.5") else multiplier
    if staged.units is None or staged.unit_value is None or staged.haircut is None:
        staged.errors.append(
            "SCPI inputs not found on the Balance sheet (Haircut, Valeur de retrait, "
            "Number of shares)."
        )

    for r, row in enumerate(balance_formulas):
        for c, cell in enumerate(row):
            if isinstance(cell, str) and f"{SHEET}!" in cell and c >= 1:
                staged.asset_name = str(row[0] or "").strip()
                staged.loan_name = str(row[c - 1] or "").strip()
                values = balance_values[r] if r < len(balance_values) else ()
                asset = _number(values[1]) if len(values) > 1 else None
                loan = _number(values[c]) if len(values) > c else None
                staged.workbook_asset_minor = round_to_minor(asset)[0] if asset else None
                staged.workbook_loan_minor = round_to_minor(loan)[0] if loan else None
                break
        if staged.loan_name:
            break
    if not staged.loan_name:
        staged.errors.append("No Balance sheet row refers to the Amortization sheet.")

    if staged.currency != "CHF" and rate is None:
        staged.warnings.append(f"No linked {staged.currency}/CHF rate found; enter it later.")
    if rate is not None and staged.value is not None and staged.workbook_asset_minor:
        mine = round_to_minor(staged.value * rate)[0]
        if abs(mine - staged.workbook_asset_minor) > 100:
            staged.warnings.append(
                f"Asset value {amount_text(mine, grouped=True)} CHF differs from the "
                "balance sheet's "
                f"{amount_text(staged.workbook_asset_minor, grouped=True)}."
            )
    if rate is not None and staged.terms is not None and staged.workbook_loan_minor:
        balance = status(staged.terms, on or date.today()).balance
        mine = round_to_minor(balance * rate)[0]
        if abs(mine - staged.workbook_loan_minor) > 100:
            staged.warnings.append(
                f"Loan balance {amount_text(mine, grouped=True)} CHF differs from the "
                "balance sheet's "
                f"{amount_text(staged.workbook_loan_minor, grouped=True)} (a different month?)."
            )
    return staged


def read_real_estate(path: Path, on: date | None = None) -> RealEstateImport:
    from openpyxl import load_workbook

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        value_book = load_workbook(path, read_only=True, data_only=True)
        formula_book = load_workbook(path, read_only=True, data_only=False)
        try:
            if SHEET not in value_book.sheetnames or "Balance sheet" not in value_book.sheetnames:
                staged = RealEstateImport(path.name)
                staged.errors.append(
                    f"The workbook needs the '{SHEET}' and 'Balance sheet' sheets."
                )
                return staged
            amortization = [tuple(r) for r in value_book[SHEET].iter_rows(values_only=True)]
            balance = [tuple(r) for r in value_book["Balance sheet"].iter_rows(values_only=True)]
            formulas = [
                tuple(c if isinstance(c, str | int | float) or c is None else str(c) for c in r)
                for r in formula_book["Balance sheet"].iter_rows(values_only=True)
            ]
        finally:
            value_book.close()
            formula_book.close()
    currency = (
        "EUR"
        if any(isinstance(c, str) and "€" in c for row in amortization[:10] for c in row)
        else "CHF"
    )
    rate = linked_rate(path, balance, f"{currency}/CHF") if currency != "CHF" else None
    return parse_real_estate(amortization, balance, formulas, rate, path.name, on)
