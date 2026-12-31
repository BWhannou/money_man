"""Income received outside the payslip: the SCPI's distributions.

Going forward each distribution is entered by hand (date and amount in EUR, see
``stage_receipt``). The history was imported once from the workbook:

The workbook's ``snapshots`` sheet holds a small table (columns ``dateOp``, ``label``,
``amount``) of the distributions received from the SCPI, in EUR. Each is converted to CHF at
the EUR/CHF close of its month (Yahoo history), else at the latest stored rate.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from ..models.money import round_to_minor
from ..models.month import month_text
from .market_prices import FetchHistory

SCPI = "scpi_distribution"
_NAMESPACE = uuid.UUID("5d0c2c8e-7f3e-4a54-9d0a-2b51c6d8e913")


@dataclass(frozen=True)
class IncomeReceipt:
    id: str
    kind: str
    receipt_date: date
    amount: Decimal
    currency: str
    chf_minor: int
    fx_rate: Decimal | None
    source: str


@dataclass
class ReceiptsImport:
    rows: list[tuple[date, Decimal]] = field(default_factory=list)
    receipts: list[IncomeReceipt] = field(default_factory=list)
    issues: list[tuple[str, str]] = field(default_factory=list)

    @property
    def errors(self) -> list[str]:
        return [message for severity, message in self.issues if severity == "error"]


def parse_scpi_table(values: list[tuple]) -> ReceiptsImport:
    """Rows of the sheet (as tuples); the table starts at the row holding ``dateOp``."""
    staged = ReceiptsImport()
    start = None
    for r, row in enumerate(values):
        for c, cell in enumerate(row):
            if isinstance(cell, str) and cell.strip().lower() == "dateop":
                start = (r, c)
                break
        if start:
            break
    if start is None:
        staged.issues.append(("error", "No 'dateOp' table in the snapshots sheet."))
        return staged
    r0, c0 = start
    for row in values[r0 + 1 :]:
        cells = list(row[c0 : c0 + 3]) + [None] * 3
        day, _label, amount = cells[0], cells[1], cells[2]
        if day is None and amount is None:
            break
        if not isinstance(day, (date, datetime)) or not isinstance(amount, (int, float)):
            staged.issues.append(("warning", f"Row skipped: {day!r}, {amount!r}."))
            continue
        when = day.date() if isinstance(day, datetime) else day
        staged.rows.append((when, Decimal(repr(float(amount)))))
    staged.rows.sort()
    return staged


def convert(
    staged: ReceiptsImport,
    currency: str,
    fetch: FetchHistory | None,
    fallback: tuple[Decimal, date | None] | None,
    source: str,
) -> ReceiptsImport:
    """Value each row in CHF: the month's close of ``<CUR>CHF=X``, else ``fallback``."""
    monthly: dict[str, Decimal] = {}
    if currency != "CHF" and fetch is not None:
        history = fetch(f"{currency}CHF=X")
        if history is not None:
            monthly = {month_text(day): close for day, close in history.closes}
    used_fallback = 0
    for day, amount in staged.rows:
        rate: Decimal | None = Decimal(1) if currency == "CHF" else monthly.get(month_text(day))
        if rate is None and fallback is not None:
            rate, used_fallback = fallback[0], used_fallback + 1
        if rate is None:
            staged.issues.append(("error", f"No {currency}/CHF rate for {day}."))
            continue
        staged.receipts.append(
            IncomeReceipt(
                str(uuid.uuid5(_NAMESPACE, f"{SCPI}|{day}|{amount}")),
                SCPI,
                day,
                amount,
                currency,
                round_to_minor(amount * rate)[0],
                None if currency == "CHF" else rate,
                source,
            )
        )
    if used_fallback and fallback is not None:
        staged.issues.append(
            (
                "warning",
                f"{used_fallback} distribution(s) valued at the stored rate {fallback[0]} "
                f"of {fallback[1]}: no Yahoo rate for their month.",
            )
        )
    return staged


def read_scpi_distributions(path: Path) -> ReceiptsImport:
    from openpyxl import load_workbook

    workbook = load_workbook(path, data_only=True, read_only=True, keep_vba=False)
    try:
        name = next((n for n in workbook.sheetnames if n.lower() == "snapshots"), None)
        if name is None:
            staged = ReceiptsImport()
            staged.issues.append(("error", "No 'snapshots' sheet in the workbook."))
            return staged
        values = list(workbook[name].iter_rows(max_row=200, max_col=30, values_only=True))
    finally:
        workbook.close()
    return parse_scpi_table(values)


def stage_receipt(
    day: date,
    amount: Decimal,
    currency: str,
    rate: Decimal | None,
    fetch: FetchHistory | None,
    fallback: tuple[Decimal, date | None] | None,
) -> ReceiptsImport:
    """One distribution typed in by hand. ``rate``: the CHF per unit typed in, else the
    month's close from Yahoo, else ``fallback`` (with a warning)."""
    if amount <= 0:
        raise ValueError("The amount must be positive.")
    staged = ReceiptsImport(rows=[(day, amount)])
    if rate is not None:
        if rate <= 0:
            raise ValueError("An exchange rate must be positive.")
        staged.receipts.append(
            IncomeReceipt(
                str(uuid.uuid5(_NAMESPACE, f"{SCPI}|{day}|{amount}")),
                SCPI,
                day,
                amount,
                currency,
                round_to_minor(amount * rate)[0],
                None if currency == "CHF" else rate,
                "entered",
            )
        )
        return staged
    staged = convert(staged, currency, fetch, fallback, "entered")
    if staged.errors:
        raise ValueError(f"No {currency}/CHF rate for {day}: type the rate.")
    return staged
