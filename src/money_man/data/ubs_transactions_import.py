"""The transaction list of UBS e-banking (Portfolio > Transactions > Export, CSV).

Imported once a year, like the positions export, to check the year-on-year split of net
worth (docs/import_workflows.md): what was put into each portfolio and taken out of it.

One header row, then one row per transaction, then a footer "Transaction list: All
transactions from DD.MM.YYYY to DD.MM.YYYY". Columns are separated by semicolons, numbers
use a dot and dates are DD.MM.YYYY. Two kinds of row:

- a trade ("Purchase from issue", "Sale", "Redemption"...): "Number/Amt." is the units and
  "Trans. price" the price per unit in the price's currency (the second "Ccy."; an average
  price of several orders ends in " a", e.g. "46.38 a"); "Trans. value" is rounded to the
  franc, so the amount is units x price x "Exchange rate" (none for CHF), to the centime;
- a distribution ("Dividend ...", "Capital gain ..."): "Number/Amt." is the amount itself,
  in the security's currency (the first "Ccy."), times the exchange rate.

How each counts in the split: a purchase is money put in (a savings plan's monthly debit);
a sale or a redemption is money taken out (paid to the current account); a distribution is
market (it stays in the portfolio). Anything else is listed and left out.
"""

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from ..models.money import round_to_minor

HEADER = "Valuation date"
FORMAT = "ubs_transactions"
MONEY_IN, MONEY_OUT, DISTRIBUTION, OTHER = "money in", "money out", "distribution", "other"
_KINDS = (
    (("purchase",), MONEY_IN),
    (("sale", "redemption"), MONEY_OUT),
    (("dividend", "capital gain", "distribution", "interest"), DISTRIBUTION),
)
_PORTFOLIO = re.compile(r"^[0-9]{4} [0-9]{8} [0-9A-Z]{4}$")
_PERIOD = re.compile(r"from (\d{2}\.\d{2}\.\d{4}) to (\d{2}\.\d{2}\.\d{4})")


@dataclass(frozen=True)
class UbsTransaction:
    trade_date: date
    booked: date  # when the units or the cash show in the portfolio (what a balance sees)
    description: str  # "Purchase from issue", "Dividend without Bank Declaration"...
    kind: str  # MONEY_IN, MONEY_OUT, DISTRIBUTION or OTHER
    isin: str
    name: str
    amount_minor: int  # CHF, positive; the kind says which way it goes
    units: Decimal | None  # trades only
    reference: str  # the order number or the external reference

    @property
    def flow_minor(self) -> int:
        """Money put in (+) or taken out (-) of the portfolio; 0 for the rest."""
        return {MONEY_IN: self.amount_minor, MONEY_OUT: -self.amount_minor}.get(self.kind, 0)


@dataclass
class UbsTransactionList:
    number: str  # the portfolio, e.g. "0243 00123456 0005"
    transactions: list[UbsTransaction] = field(default_factory=list)

    @property
    def short(self) -> str:
        return self.number.split()[-1]

    @property
    def money_in_minor(self) -> int:
        return sum(t.flow_minor for t in self.transactions if t.kind == MONEY_IN)

    @property
    def money_out_minor(self) -> int:
        return -sum(t.flow_minor for t in self.transactions if t.kind == MONEY_OUT)

    @property
    def distributions_minor(self) -> int:
        return sum(t.amount_minor for t in self.transactions if t.kind == DISTRIBUTION)


@dataclass
class UbsTransactionExport:
    portfolios: list[UbsTransactionList] = field(default_factory=list)
    period: tuple[date, date] | None = None  # the footer's "from ... to ..."
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _decimal(text: str) -> Decimal | None:
    cleaned = (text or "").replace("'", "").strip()
    if not cleaned:
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _day(text: str) -> date | None:
    try:
        return datetime.strptime(text.strip(), "%d.%m.%Y").date()
    except ValueError:
        return None


def _kind(description: str) -> str:
    text = description.lower()
    for words, kind in _KINDS:
        if any(word in text for word in words):
            return kind
    return OTHER


def looks_like_ubs_transactions(text: str) -> bool:
    first = text.lstrip("\ufeff").split("\n", 1)[0]
    return first.startswith(HEADER + ";") and "Trade date" in first


def parse_ubs_transactions(text: str) -> UbsTransactionExport:
    export = UbsTransactionExport()
    if not looks_like_ubs_transactions(text):
        export.errors.append("Not a UBS transaction list (no 'Valuation date' header).")
        return export
    by_number: dict[str, UbsTransactionList] = {}
    header: list[str] | None = None
    for line, row in enumerate(csv.reader(io.StringIO(text.lstrip("\ufeff")), delimiter=";"), 1):
        if not row or not any(cell.strip() for cell in row):
            continue
        first = row[0].strip()
        if first == HEADER:
            header = [cell.strip() for cell in row]
            continue
        if first.startswith("Transaction list"):
            found = _PERIOD.search(first)
            start, end = (_day(found[1]), _day(found[2])) if found else (None, None)
            if start and end:
                export.period = (start, end)
            continue
        if header is None or len(row) < len(header) - 2:
            continue
        # "Ccy." comes twice: the security's currency, then the price's. Read by position.
        cells = [cell.strip() for cell in row]
        column = {name: i for i, name in reversed(list(enumerate(header)))}
        currencies = [i for i, name in enumerate(header) if name == "Ccy."]
        number = cells[column["Portfolio"]]
        trade_date = _day(cells[column["Trade date"]])
        if not _PORTFOLIO.match(number) or trade_date is None:
            export.errors.append(f"Line {line}: no portfolio or trade date.")
            continue
        description = cells[column["Description 1"]]
        kind = _kind(description)
        quantity = _decimal(cells[column["Number/Amt."]])
        price = _decimal(cells[column["Trans. price"]].removesuffix(" a").removesuffix("a"))
        rate = _decimal(cells[column["Exchange rate"]]) if "Exchange rate" in column else None
        if kind in (MONEY_IN, MONEY_OUT):
            if quantity is None or price is None:
                export.errors.append(f"Line {line}: a trade without units or price.")
                continue
            currency = cells[currencies[-1]] if currencies else "CHF"
            amount, units = abs(quantity * price), abs(quantity)
        else:
            if quantity is None:
                export.errors.append(f"Line {line}: no amount.")
                continue
            currency = cells[currencies[0]] if currencies else "CHF"
            amount, units = abs(quantity), None
        if currency and currency != "CHF":
            if rate is None:
                export.errors.append(f"Line {line}: an amount in {currency} without a rate.")
                continue
            amount *= rate
        reference = cells[column["Order no."]] or cells[column["External reference"]]
        portfolio = by_number.setdefault(number, UbsTransactionList(number))
        transaction = UbsTransaction(
            trade_date,
            _day(cells[column["Booking"]]) or trade_date,
            description,
            kind,
            cells[column["ISIN"]],
            cells[column["Description 2"]],
            round_to_minor(amount)[0],
            units,
            reference,
        )
        portfolio.transactions.append(transaction)
        if kind == OTHER:
            export.warnings.append(
                f"Portfolio {portfolio.short}, {trade_date:%d.%m.%Y}: {description!r} is "
                "neither a trade nor a distribution; left out of the split."
            )
    for portfolio in by_number.values():
        portfolio.transactions.sort(key=lambda t: (t.trade_date, t.reference))
    export.portfolios = list(by_number.values())
    if export.period is None and export.portfolios:
        days = [t.trade_date for p in export.portfolios for t in p.transactions]
        export.warnings.append("No period in the footer: the trades' dates are used.")
        export.period = (min(days), max(days))
    return export
