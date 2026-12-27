"""Read bank and card statement exports into rows ready to import (ROADMAP.md Phase 3).

Supported layouts, detected from the header row:

- ``swisscard``: Swisscard CSV (comma, UTF-8). ``Debit/Credit`` gives the direction.
- ``ubs_card``: UBS credit-card CSV (``sep=;`` first line, Windows-1252). One of ``Débit`` or
  ``Crédit`` is filled; a purchase not booked yet has neither, and is skipped (reported) until
  a later export books it. The trailing total row is skipped. The French and English exports
  have been checked against real files; the German headers are mapped by name.
- ``revolut``: Revolut account statement (XLSX or CSV). Signed amounts; a fee becomes its own
  row. Only completed rows of one product (``Current`` by default) are read.
- ``ubs_account``: UBS current account CSV (``Account number:`` and the period on the first
  lines, then ``Trade date;...``). Only the money sent to Wise and the money back from Revolut
  are kept, set aside as transfers: the cash flow statement estimates the spending done through
  Revolut and Wise with them (``services/cash_flow.py``). Everything else on the account is
  counted elsewhere: the salary from the payslips, bills from the fixed costs, card bills from
  the card statements, the rest are transfers between the user's accounts.

Everything is CHF (ROADMAP.md section 1): a row in another currency is skipped and reported.
Personal identifiers in the exports (card and account numbers, cardholder names) are never
read into the result.
"""

import csv
import io
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from ..models.money import round_to_minor

INFLOW = "inflow"
OUTFLOW = "outflow"

FORMAT_LABELS = {
    "swisscard": "Swisscard",
    "ubs_card": "UBS credit card",
    "revolut": "Revolut",
    "ubs_account": "UBS current account",
}
WISE, REVOLUT = "Wise", "Revolut"  # counterparties of the rows kept from a UBS current account


@dataclass(frozen=True)
class StatementRow:
    transaction_date: date
    amount_minor: int  # always positive; see direction
    direction: str  # INFLOW (money into the account) or OUTFLOW
    description: str
    counterparty: str | None = None
    source_category: str | None = None
    excluded: bool = False  # neither income nor expense (currency exchange)
    key: str = ""  # extra identity for the fingerprint, e.g. a timestamp

    @property
    def signed_minor(self) -> int:
        return self.amount_minor if self.direction == INFLOW else -self.amount_minor


@dataclass(frozen=True)
class StatementIssue:
    severity: str  # "error" blocks the import, "warning" and "info" do not
    message: str


@dataclass
class Statement:
    source_file: str
    source_format: str
    rows: list[StatementRow] = field(default_factory=list)
    issues: list[StatementIssue] = field(default_factory=list)
    products: tuple[str, ...] = ()  # Revolut only: every product found in the file
    product: str | None = None  # Revolut only: the product read
    covered: tuple[date, date] | None = None  # the period the file states, when it states one

    @property
    def errors(self) -> list[StatementIssue]:
        return [issue for issue in self.issues if issue.severity == "error"]

    @property
    def period(self) -> tuple[date, date] | None:
        if self.covered:
            return self.covered
        if not self.rows:
            return None
        days = [row.transaction_date for row in self.rows]
        return min(days), max(days)

    @property
    def label(self) -> str:
        return FORMAT_LABELS.get(self.source_format, self.source_format)

    def add(self, severity: str, message: str) -> None:
        self.issues.append(StatementIssue(severity, message))


class UnknownStatementError(ValueError):
    """The file is not one of the supported statement layouts."""


# --- Small helpers ---------------------------------------------------------------------------


def _clean(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _fix_mojibake(text: str) -> str:
    """Undo UTF-8 read as Windows-1252 ('GENÃˆVE' -> 'GENÈVE'), as found in Swisscard files."""
    if "Ã" not in text and "â€" not in text:
        return text
    try:
        return text.encode("cp1252").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def _amount(value: Any) -> Decimal:
    if isinstance(value, int | float):
        return Decimal(str(value))
    text = re.sub(r"[\s'’]", "", str(value or ""))
    if "," in text and "." not in text:
        text = text.replace(",", ".")
    try:
        return Decimal(text)
    except InvalidOperation:
        raise ValueError(f"{value!r} is not an amount") from None


def _cents(value: Decimal) -> int:
    minor, rounded = round_to_minor(value)
    if rounded:
        raise ValueError(f"{value} has more than two decimals")
    return minor


def _date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    match = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text)
    if match:
        day, month, year = (int(g) for g in match.groups())
        return date(year, month, day)
    return datetime.fromisoformat(text).date()


def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252")


def _first_of(row: Mapping[str, Any], names: Sequence[str]) -> Any:
    for name in names:
        if name in row:
            return row[name]
    return None


# --- Swisscard -------------------------------------------------------------------------------

SWISSCARD_HEADERS = {"Transaction date", "Description", "Amount", "Debit/Credit"}
# The export follows the language of the Swisscard site: French names to the English ones.
SWISSCARD_FRENCH = {
    "Date transaction": "Transaction date",
    "Commerçant": "Merchant",
    "Monnaie": "Currency",
    "Montant": "Amount",
    "Débit/Crédit": "Debit/Credit",
    "Statut": "Status",
    "Catégorie de commerçant": "Merchant Category",
    "Catégorie enregistrée": "Registered Category",
}
SWISSCARD_DIRECTIONS = {"debit": OUTFLOW, "débit": OUTFLOW, "credit": INFLOW, "crédit": INFLOW}
SWISSCARD_POSTED = ("posted", "comptabilisée")


def _is_swisscard_header(header: Iterable[str]) -> bool:
    return {SWISSCARD_FRENCH.get(name, name) for name in header} >= SWISSCARD_HEADERS


def parse_swisscard(text: str, source_file: str = "") -> Statement:
    statement = Statement(source_file, "swisscard")
    skipped_status: Counter[str] = Counter()
    skipped_currency: Counter[str] = Counter()
    reader = csv.DictReader(io.StringIO(text))
    names = [_clean(name) for name in reader.fieldnames or ()]
    reader.fieldnames = [SWISSCARD_FRENCH.get(name, name) for name in names]
    for number, row in enumerate(reader, start=2):
        if not any((value or "").strip() for value in row.values()):
            continue
        status = _clean(row.get("Status"))
        if status and status.lower() not in SWISSCARD_POSTED:
            skipped_status[status] += 1
            continue
        currency = _clean(row.get("Currency")) or "CHF"
        if currency != "CHF":
            skipped_currency[currency] += 1
            continue
        try:
            day = _date(row["Transaction date"])
            amount = _cents(abs(_amount(row["Amount"])))
        except (KeyError, ValueError) as error:
            statement.add("error", f"Line {number}: {error}.")
            continue
        kind = _clean(row.get("Debit/Credit")).lower()
        if kind not in SWISSCARD_DIRECTIONS:
            statement.add("error", f"Line {number}: Debit/Credit is {kind!r}.")
            continue
        if amount == 0:
            continue
        statement.rows.append(
            StatementRow(
                transaction_date=day,
                amount_minor=amount,
                direction=SWISSCARD_DIRECTIONS[kind],
                description=_fix_mojibake(_clean(row.get("Description"))),
                counterparty=_fix_mojibake(_clean(row.get("Merchant"))) or None,
                source_category=_clean(row.get("Registered Category"))
                or _clean(row.get("Merchant Category"))
                or None,
            )
        )
    for status, count in skipped_status.items():
        statement.add("info", f"{count} row(s) with status {status!r} skipped (not final).")
    for currency, count in skipped_currency.items():
        statement.add("warning", f"{count} row(s) in {currency} skipped: only CHF is supported.")
    return statement


# --- UBS credit card -------------------------------------------------------------------------

UBS_COLUMNS = {
    "date": ("Date d'achat", "Purchase date", "Einkaufsdatum"),
    "text": ("Texte comptable", "Booking text", "Buchungstext"),
    "sector": ("Secteur", "Sector", "Branche"),
    "currency": ("Monnaie", "Currency", "Währung"),
    "debit": ("Débit", "Debit", "Belastung"),
    "credit": ("Crédit", "Credit", "Gutschrift"),
}


def _is_ubs_header(header: Iterable[str]) -> bool:
    names = set(header)
    return all(any(alias in names for alias in aliases) for aliases in UBS_COLUMNS.values())


def parse_ubs_card(text: str, source_file: str = "") -> Statement:
    statement = Statement(source_file, "ubs_card")
    lines = text.splitlines()
    if lines and lines[0].lower().startswith("sep="):
        lines = lines[1:]
    skipped_currency: Counter[str] = Counter()
    pending = 0
    for number, row in enumerate(csv.DictReader(lines, delimiter=";"), start=3):
        raw_date = _clean(_first_of(row, UBS_COLUMNS["date"]))
        debit = _clean(_first_of(row, UBS_COLUMNS["debit"]))
        credit = _clean(_first_of(row, UBS_COLUMNS["credit"]))
        if not raw_date:
            continue  # blank line or the closing total row
        if debit and credit:
            continue  # a total row
        if not debit and not credit:
            pending += 1  # not booked yet: the next export has it
            continue
        currency = _clean(_first_of(row, UBS_COLUMNS["currency"])) or "CHF"
        if currency != "CHF":
            skipped_currency[currency] += 1
            continue
        try:
            day = _date(raw_date)
            amount = _cents(abs(_amount(debit or credit)))
        except ValueError as error:
            statement.add("error", f"Line {number}: {error}.")
            continue
        if amount == 0:
            continue
        description = _clean(_first_of(row, UBS_COLUMNS["text"]))
        # "Coop-2334 Lausanne       Lausanne     CHE": the merchant is the first column block.
        raw_text = str(_first_of(row, UBS_COLUMNS["text"]) or "").strip()
        merchant = re.split(r"\s{2,}", raw_text)[0].strip() if raw_text else ""
        twint = re.match(r"TWINT\s*\*\s*(.*)", raw_text, re.IGNORECASE)
        if twint:  # "TWINT  *Digitec Galaxu   ZUrich": the merchant follows the star
            behind = re.split(r"\s{2,}", twint.group(1))[0].strip()
            # "Sent to Y.?.": money sent to a person, whose initials are not kept
            merchant = "TWINT sent" if behind.lower().startswith("sent to") else behind
        statement.rows.append(
            StatementRow(
                transaction_date=day,
                amount_minor=amount,
                direction=OUTFLOW if debit else INFLOW,
                description=description,
                counterparty=merchant or None,
                source_category=_clean(_first_of(row, UBS_COLUMNS["sector"])) or None,
            )
        )
    for currency, count in skipped_currency.items():
        statement.add("warning", f"{count} row(s) in {currency} skipped: only CHF is supported.")
    if pending:
        statement.add(
            "info",
            f"{pending} purchase(s) not booked yet skipped: a later export will have them.",
        )
    return statement


# --- UBS current account ---------------------------------------------------------------------

UBS_ACCOUNT_HEADER = "Trade date;Trade time;Booking date"


def looks_like_ubs_account(text: str) -> bool:
    lines = text.lstrip("\ufeff").splitlines()
    return (
        bool(lines)
        and lines[0].startswith("Account number:")
        and any(line.startswith(UBS_ACCOUNT_HEADER) for line in lines[:20])
    )


def parse_ubs_account(text: str, source_file: str = "") -> Statement:
    statement = Statement(source_file, "ubs_account")
    lines = text.lstrip("\ufeff").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(UBS_ACCOUNT_HEADER))
    stated = {}
    for line in lines[:start]:
        cells = line.split(";")
        if len(cells) > 1 and cells[0] in ("From:", "Until:"):
            stated[cells[0]] = cells[1].strip()
    try:
        statement.covered = (_date(stated["From:"]), _date(stated["Until:"]))
    except (KeyError, ValueError):
        statement.add("error", "No 'From:' and 'Until:' period at the top of the file.")
    left_out = 0
    for number, row in enumerate(csv.DictReader(lines[start:], delimiter=";"), start=start + 2):
        debit, credit = _clean(row.get("Debit")), _clean(row.get("Credit"))
        if not debit and not credit:
            continue
        who = _clean(row.get("Description1"))
        details = _clean(row.get("Description3"))
        if debit and re.search(r"\b(Transfer)?Wise\b", who, re.IGNORECASE):
            kind = WISE
        elif credit and re.search(r"revolut", f"{who} {details}", re.IGNORECASE):
            kind = REVOLUT
        else:
            left_out += 1
            continue
        if _clean(row.get("Currency")) not in ("", "CHF"):
            statement.add("warning", f"Line {number}: not in CHF; skipped.")
            continue
        try:
            day = _date(_clean(row.get("Booking date")) or _clean(row.get("Trade date")))
            amount = _cents(abs(_amount(debit or credit)))
        except ValueError as error:
            statement.add("error", f"Line {number}: {error}.")
            continue
        statement.rows.append(
            StatementRow(
                transaction_date=day,
                amount_minor=amount,
                direction=OUTFLOW if debit else INFLOW,
                description="Sent to Wise" if kind == WISE else "Back from Revolut",
                counterparty=kind,
                excluded=True,
                key=_clean(row.get("Transaction no.")),
            )
        )
    statement.add(
        "info",
        f"Only the {len(statement.rows)} row(s) with Wise and Revolut are kept, as transfers; "
        f"{left_out} other row(s) are counted elsewhere (payslips, fixed costs, card "
        "statements) or are transfers between your accounts.",
    )
    return statement


# --- Revolut ---------------------------------------------------------------------------------

REVOLUT_HEADERS = {"Type", "Product", "Started Date", "Description", "Amount", "Currency", "State"}


def parse_revolut(
    records: Iterable[Mapping[str, Any]], source_file: str = "", product: str | None = None
) -> Statement:
    statement = Statement(source_file, "revolut")
    records = list(records)
    products = Counter(_clean(r.get("Product")) for r in records if _clean(r.get("Product")))
    statement.products = tuple(sorted(products))
    chosen = product or ("Current" if "Current" in products else None)
    if chosen is None and products:
        chosen = products.most_common(1)[0][0]
    statement.product = chosen

    skipped_state: Counter[str] = Counter()
    skipped_currency: Counter[str] = Counter()
    other_products: Counter[str] = Counter()
    for number, record in enumerate(records, start=2):
        if not any(_clean(v) for v in record.values()):
            continue
        record_product = _clean(record.get("Product"))
        if chosen and record_product and record_product != chosen:
            other_products[record_product] += 1
            continue
        state = _clean(record.get("State")).upper()
        if state != "COMPLETED":
            skipped_state[state or "blank"] += 1
            continue
        currency = _clean(record.get("Currency")) or "CHF"
        if currency != "CHF":
            skipped_currency[currency] += 1
            continue
        try:
            started = record.get("Started Date")
            day = _date(started)
            amount = _cents(_amount(record.get("Amount")))
            fee = _cents(_amount(record.get("Fee") or 0))
        except ValueError as error:
            statement.add("error", f"Row {number}: {error}.")
            continue
        kind = _clean(record.get("Type")).upper()
        description = _clean(record.get("Description"))
        stamp = started.isoformat() if isinstance(started, datetime) else _clean(started)
        if amount:
            statement.rows.append(
                StatementRow(
                    transaction_date=day,
                    amount_minor=abs(amount),
                    direction=INFLOW if amount > 0 else OUTFLOW,
                    description=description,
                    counterparty=description or None,
                    source_category=kind.replace("_", " ").title() or None,
                    excluded=kind == "EXCHANGE",
                    key=stamp,
                )
            )
        if fee:
            statement.rows.append(
                StatementRow(
                    transaction_date=day,
                    amount_minor=abs(fee),
                    direction=OUTFLOW if fee > 0 else INFLOW,
                    description=f"Fee: {description}",
                    counterparty="Revolut",
                    source_category="Fee",
                    key=f"{stamp}:fee",
                )
            )
    for name, count in other_products.items():
        statement.add("info", f"{count} row(s) of the Revolut {name!r} product not read.")
    for state, count in skipped_state.items():
        statement.add("info", f"{count} row(s) in state {state} skipped (not final).")
    for currency, count in skipped_currency.items():
        statement.add("warning", f"{count} row(s) in {currency} skipped: only CHF is supported.")
    exchanges = sum(row.excluded for row in statement.rows)
    if exchanges:
        statement.add(
            "info",
            f"{exchanges} currency exchange(s) marked as neither income nor expense.",
        )
    return statement


# --- Detection -------------------------------------------------------------------------------


def _records_from_xlsx(path: Path) -> list[dict[str, Any]]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = list(workbook.worksheets[0].iter_rows(values_only=True))
    finally:
        workbook.close()
    if not rows:
        return []
    header = [_clean(cell) for cell in rows[0]]
    return [dict(zip(header, row, strict=False)) for row in rows[1:]]


def parse_statement_text(text: str, source_file: str = "", product: str | None = None) -> Statement:
    """Detect a CSV statement layout from its header and parse it."""
    text = text.lstrip("\ufeff")
    if looks_like_ubs_account(text):
        return parse_ubs_account(text, source_file)
    lines = text.splitlines()
    body = lines[1:] if lines and lines[0].lower().startswith("sep=") else lines
    if not body:
        raise UnknownStatementError("The file is empty.")
    semicolon = next(csv.reader([body[0]], delimiter=";"))
    comma = next(csv.reader([body[0]]))
    if _is_ubs_header(_clean(h) for h in semicolon):
        return parse_ubs_card(text, source_file)
    if _is_swisscard_header(_clean(h) for h in comma):
        return parse_swisscard(text, source_file)
    if REVOLUT_HEADERS <= {_clean(h) for h in comma}:
        return parse_revolut(csv.DictReader(io.StringIO("\n".join(body))), source_file, product)
    raise UnknownStatementError(
        "Unknown statement layout. Supported: Swisscard CSV, UBS credit-card CSV, "
        "UBS current account CSV, Revolut statement (XLSX or CSV)."
    )


def read_statement(path: Path, product: str | None = None) -> Statement:
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        records = _records_from_xlsx(path)
        if records and REVOLUT_HEADERS <= set(records[0]):
            return parse_revolut(records, path.name, product)
        raise UnknownStatementError(
            "Unknown spreadsheet layout. Only the Revolut account statement is supported."
        )
    return parse_statement_text(_decode(path.read_bytes()), path.name, product)
