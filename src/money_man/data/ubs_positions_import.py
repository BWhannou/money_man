"""The positions export of UBS e-banking (Portfolio > Positions > Export, CSV).

One file holds one or more portfolios (e.g. ``0243 00123456 0005``: a key4 pot), each a
block of lines under a repeated header row; the file ends with "Valued in", "Export
created on" and "Number of positions" lines. Columns are separated by semicolons, numbers
use a dot and dates are DD.MM.YYYY.

Per security: ISIN, name, currency, units, cost value (CHF, whole francs), market price
(in the security's currency) and its date, and market value (CHF, whole francs). The fund
account's cash ("Liquidity - Accounts") is kept per portfolio.
"""

import csv
import io
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from ..models.money import from_minor, round_to_minor

HEADER = "Banking relationship"
FORMAT = "ubs_positions"


@dataclass(frozen=True)
class UbsHolding:
    isin: str
    name: str
    currency: str
    units: Decimal
    cost_minor: int | None
    price: Decimal | None  # market price, in ``currency``
    price_date: date | None
    value_minor: int  # market value in CHF
    fx_rate: Decimal | None = None  # CHF per unit of ``currency``, from the export

    @property
    def chf_price(self) -> Decimal | None:
        """CHF per unit: the market price at the export's exchange rate, else the market
        value over the units (UBS rounds the value to the franc: close, not exact)."""
        if self.price is not None and self.currency == "CHF":
            return self.price
        if self.price is not None and self.fx_rate:
            return (self.price * self.fx_rate).quantize(Decimal("0.000001"))
        if not self.units:
            return None
        return (from_minor(self.value_minor) / self.units).quantize(Decimal("0.000001"))


@dataclass
class UbsPortfolio:
    number: str  # the portfolio, e.g. "0243 00123456 0005"
    holdings: list[UbsHolding] = field(default_factory=list)
    cash_minor: int = 0

    @property
    def short(self) -> str:
        """The portfolio's own number (its last group), e.g. "0005"."""
        return self.number.split()[-1]

    @property
    def value_minor(self) -> int:
        return sum(h.value_minor for h in self.holdings) + self.cash_minor

    @property
    def as_of(self) -> date | None:
        dates = [h.price_date for h in self.holdings if h.price_date]
        return max(dates) if dates else None


@dataclass
class UbsExport:
    portfolios: list[UbsPortfolio] = field(default_factory=list)
    created: date | None = None
    errors: list[str] = field(default_factory=list)


def _decimal(text: str) -> Decimal | None:
    cleaned = (text or "").replace("'", "").strip()
    if not cleaned:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _minor(text: str) -> int | None:
    value = _decimal(text)
    return None if value is None else round_to_minor(value)[0]


def _day(text: str) -> date | None:
    try:
        return datetime.strptime(text.strip(), "%d.%m.%Y").date()
    except ValueError:
        return None


def looks_like_ubs_positions(text: str) -> bool:
    return text.lstrip("﻿").startswith(HEADER + ";")


_RATE = re.compile(r"^([A-Z]{3})/CHF$")
_PORTFOLIO = re.compile(r"^[0-9]{4} [0-9]{8} [0-9A-Z]{4}$")


def parse_ubs_positions(text: str) -> UbsExport:
    export = UbsExport()
    if not looks_like_ubs_positions(text):
        export.errors.append("Not a UBS positions export (no 'Banking relationship' header).")
        return export
    by_number: dict[str, UbsPortfolio] = {}
    header: list[str] | None = None
    rates: dict[str, Decimal] = {}
    for line, row in enumerate(csv.reader(io.StringIO(text.lstrip("﻿")), delimiter=";"), 1):
        if not row or not any(cell.strip() for cell in row):
            continue
        first = row[0].strip()
        if first == HEADER:
            header = [cell.strip() for cell in row]
            continue
        rate = _RATE.match(first)
        if rate and len(row) > 1 and _decimal(row[1]):
            rates[rate.group(1)] = _decimal(row[1]) or Decimal(0)
            continue
        if first.startswith("Export created on:"):
            stamp = first.split(":", 1)[1].strip().split(" ")[0]
            export.created = _day(stamp)
            continue
        if header is None or len(row) < 10 or not _PORTFOLIO.match(row[1].strip()):
            continue
        cells = dict(zip(header, (cell.strip() for cell in row), strict=False))
        number = cells["Portfolio"]
        portfolio = by_number.setdefault(number, UbsPortfolio(number))
        isin = cells.get("ISIN", "")
        if not isin:
            if cells.get("Group of products", "").startswith("Liquidity"):
                portfolio.cash_minor += _minor(cells.get("Number/Amt.", "")) or 0
            continue
        units = _decimal(cells.get("Number/Amt.", ""))
        value = _minor(cells.get("Market value", ""))
        if units is None or value is None:
            export.errors.append(f"Line {line}: {isin} has no units or market value.")
            continue
        portfolio.holdings.append(
            UbsHolding(
                isin=isin.upper(),
                name=cells.get("Description 1") or cells.get("Description") or isin,
                currency=cells.get("Ccy.", "CHF") or "CHF",
                units=units,
                cost_minor=_minor(cells.get("Cost value", "")),
                price=_decimal(cells.get("Market price", "")),
                price_date=_day(cells.get("Date", "")),
                value_minor=value,
            )
        )
    for portfolio in by_number.values():
        portfolio.holdings = [
            replace(h, fx_rate=rates.get(h.currency)) if h.currency != "CHF" else h
            for h in portfolio.holdings
        ]
    export.portfolios = list(by_number.values())
    if not export.portfolios:
        export.errors.append("No portfolio found in the export.")
    return export
