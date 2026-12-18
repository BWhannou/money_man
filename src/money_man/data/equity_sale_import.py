"""Read Equatex "Confirmation of sale" PDFs (UBS Equity Plus shares sold from the plan account).

A confirmation gives the execution date, the quantity, the sale price, the proceeds, the fees
(commissions, exchange fees, stamp tax) and the net proceeds, then one line per lot sold with
its grant date. The grant date traces a lot back to the plan:

- the date of a purchase: purchased shares released at vesting;
- the date of a delivery (1 March of plan year + 3): matching shares delivered at vesting.

The letter head holds the participant's name, address, user ID and the bank account the
proceeds are paid to. None of it is read: only the fields matched below are kept, and the
file name (which contains the user ID) is not stored.
"""

import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ..models.equity_plan import AwardKind, EquityPlanAward, EquityPlanPurchase, LotSource
from ..models.money import amount_text, round_to_minor

_NAMESPACE = uuid.UUID("5d0c2f7e-8a41-4b8e-9d0a-3f6c1e2b7a90")
_DATE = r"(\d{1,2})\s*([A-Z][a-z]{2})\s*(\d{4})"
_NUMBER = r"(-?\d+(?:\.\d+)?)"
_LINE = re.compile(
    rf"^\s*Equity\s*Plus\s+{_DATE}\s+(\d+)\s+{_NUMBER}\s*CHF\s+{_NUMBER}\s*CHF"
    rf"\s+{_NUMBER}\s*CHF"
)


@dataclass(frozen=True)
class SaleLine:
    line: int
    grant_date: date
    quantity: int
    price: Decimal
    proceeds_minor: int
    cost_basis: Decimal  # fair market value per share at vesting or purchase (tax basis)


@dataclass(frozen=True)
class StagedLot:
    line: int
    plan_year: int
    source: LotSource
    grant_date: date
    quantity: int
    net_minor: int  # share of the net proceeds, fees split by quantity


@dataclass
class SaleConfirmation:
    source_file: str
    transaction_ref: str = ""
    instrument_id: str = ""
    sale_date: date | None = None
    settlement_date: date | None = None
    quantity: int = 0
    price: Decimal = Decimal(0)
    proceeds_minor: int = 0
    fees_minor: int = 0
    net_minor: int = 0
    lines: list[SaleLine] = field(default_factory=list)
    lots: list[StagedLot] = field(default_factory=list)
    issues: list[tuple[str, str]] = field(default_factory=list)  # (severity, message)

    @property
    def id(self) -> str:
        return str(uuid.uuid5(_NAMESPACE, self.transaction_ref))

    @property
    def errors(self) -> list[str]:
        return [message for severity, message in self.issues if severity == "error"]


def _normalise(text: str) -> str:
    # Thousands separators inside numbers: thin / narrow / no-break spaces and apostrophes.
    text = re.sub(r"(?<=\d)[   '](?=\d{3}(?!\d))", "", text)
    text = text.replace(" ", " ").replace(" ", " ").replace(" ", " ")
    return "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines())


def _date(day: str, month: str, year: str) -> date:
    return datetime.strptime(f"{day} {month} {year}", "%d %b %Y").date()


def _minor(text: str) -> int:
    return round_to_minor(Decimal(text))[0]


def _find(pattern: str, text: str) -> re.Match[str] | None:
    return re.search(pattern, text, flags=re.IGNORECASE)


def parse_sale_confirmation(text: str, source_file: str = "") -> SaleConfirmation:
    """Parse the text of a confirmation (``read_sale_confirmation`` extracts it from the PDF)."""
    sale = SaleConfirmation(source_file=source_file)
    body = _normalise(text)
    if not _find(r"Confirmation\s*of\s*sale", body):
        sale.issues.append(("error", "Not an Equatex confirmation of sale."))
        return sale

    def required(label: str, pattern: str) -> re.Match[str] | None:
        match = _find(pattern, body)
        if match is None:
            sale.issues.append(("error", f"No {label} found."))
        return match

    try:
        if match := required("transaction ID", r"Transaction\s*ID:\s*([A-Z0-9]+)"):
            sale.transaction_ref = match.group(1)
        if match := required("instrument", r"Instrument:\s*([A-Z0-9.]+)"):
            sale.instrument_id = match.group(1)
        if match := required("execution date", rf"Execution\s*date:\s*{_DATE}"):
            sale.sale_date = _date(*match.groups())
        if match := _find(rf"Settlement\s*date:\s*{_DATE}", body):
            sale.settlement_date = _date(*match.groups())
        if match := required(
            "quantity", r"(?:Quantity\s*-\s*Shares|Sold\s*quantity)\s+(\d+)\s*units"
        ):
            sale.quantity = int(match.group(1))
        if match := required("sale price", rf"Sale\s*price\s+{_NUMBER}\s*CHF"):
            sale.price = Decimal(match.group(1))
        if match := required("sale proceeds", rf"Sale\s*proceeds\s+{_NUMBER}\s*CHF"):
            sale.proceeds_minor = _minor(match.group(1))
        if match := required("net proceeds", rf"Net\s*proceeds\s+{_NUMBER}\s*CHF"):
            sale.net_minor = _minor(match.group(1))
        if match := _find(rf"Total\s*debits\s+{_NUMBER}\s*CHF", body):
            sale.fees_minor = -_minor(match.group(1))
        else:
            sale.fees_minor = sale.proceeds_minor - sale.net_minor
    except (ValueError, InvalidOperation) as error:
        sale.issues.append(("error", f"Unreadable value: {error}."))
        return sale

    for line in body.splitlines():
        match = _LINE.match(line)
        if not match:
            continue
        day, month, year, quantity, price, proceeds, basis = match.groups()
        try:
            sale.lines.append(
                SaleLine(
                    line=len(sale.lines) + 1,
                    grant_date=_date(day, month, year),
                    quantity=int(quantity),
                    price=Decimal(price),
                    proceeds_minor=_minor(proceeds),
                    cost_basis=Decimal(basis),
                )
            )
        except (ValueError, InvalidOperation) as error:
            sale.issues.append(("error", f"Unreadable lot {line!r}: {error}."))

    if sale.errors:
        return sale
    if not sale.lines:
        sale.issues.append(("error", "No lot lines (Transaction details) found."))
    elif (lot_total := sum(x.quantity for x in sale.lines)) != sale.quantity:
        sale.issues.append(
            ("error", f"The lots add up to {lot_total} shares, the sale to {sale.quantity}.")
        )
    if sale.proceeds_minor - sale.fees_minor != sale.net_minor:
        sale.issues.append(("error", "Proceeds minus fees do not equal the net proceeds."))
    expected = round_to_minor(sale.price * sale.quantity)[0]
    if abs(expected - sale.proceeds_minor) > 1:
        sale.issues.append(
            ("warning", f"Quantity x price is {amount_text(expected)}, the proceeds differ.")
        )
    return sale


def read_sale_confirmation(path: Path) -> SaleConfirmation:
    try:
        from pypdf import PdfReader
    except ImportError as error:  # pragma: no cover - dependency is declared
        raise ValueError("Reading PDFs needs the pypdf package (pip install pypdf).") from error
    reader = PdfReader(str(path))
    text = "\n".join(page.extract_text(extraction_mode="layout") for page in reader.pages)
    # The file name holds the participant's user ID: keep only the transaction reference.
    sale = parse_sale_confirmation(text)
    sale.source_file = f"Equatex sale {sale.transaction_ref or '(unknown)'}"
    return sale


def allocate_lots(
    sale: SaleConfirmation,
    purchases: Iterable[EquityPlanPurchase],
    awards: Iterable[EquityPlanAward],
    already_sold: Mapping[tuple[int, LotSource], int] | None = None,
) -> None:
    """Trace each lot to a plan year and fill ``sale.lots``; problems go to ``sale.issues``.

    ``already_sold`` counts the shares of other stored sales, per (plan year, source), so the
    same shares cannot be sold twice.
    """
    sale.lots = []
    if sale.errors or not sale.lines:
        return
    purchase_years: dict[date, int] = {}
    available: dict[tuple[int, LotSource], int] = {}
    for p in purchases:
        purchase_years.setdefault(p.purchase_date, p.plan_year)
        key = (p.plan_year, LotSource.PURCHASE)
        available[key] = available.get(key, 0) + p.quantity
    delivery_years: dict[date, int] = {}
    for a in awards:
        if a.kind != AwardKind.DELIVERY:
            continue
        delivery_years.setdefault(a.grant_date, a.plan_year)
        delivery_years.setdefault(a.vest_date, a.plan_year)
        key = (a.plan_year, LotSource.DELIVERY)
        available[key] = available.get(key, 0) + int(a.quantity)

    used = dict(already_sold or {})
    remaining_net = sale.net_minor
    remaining_quantity = sale.quantity
    for line in sale.lines:
        if line.grant_date in delivery_years:
            year, source = delivery_years[line.grant_date], LotSource.DELIVERY
        elif line.grant_date in purchase_years:
            year, source = purchase_years[line.grant_date], LotSource.PURCHASE
        else:
            sale.issues.append(
                (
                    "error",
                    f"Lot {line.line}: no purchase or delivery on {line.grant_date}; "
                    "import a newer portal export first.",
                )
            )
            continue
        key = (year, source)
        used[key] = used.get(key, 0) + line.quantity
        if used[key] > available.get(key, 0):
            sale.issues.append(
                (
                    "error",
                    f"Lot {line.line}: {used[key]} {source.value} shares of plan year {year} "
                    f"sold, only {available.get(key, 0)} in the plan.",
                )
            )
        share = (
            remaining_net
            if line.quantity == remaining_quantity
            else round(sale.net_minor * line.quantity / sale.quantity)
        )
        remaining_net -= share
        remaining_quantity -= line.quantity
        sale.lots.append(
            StagedLot(
                line=line.line,
                plan_year=year,
                source=source,
                grant_date=line.grant_date,
                quantity=line.quantity,
                net_minor=share,
            )
        )
