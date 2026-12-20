"""Read a UBS 3a account's transaction list (PDF from UBS e-banking, "Account transactions"):
the account (last 4 digits only), its date and cash balance, the units bought, sold and
reinvested per fund, the payments in, the fees and the distributions
(docs/import_workflows.md, "Pillar 3a check").

Only the last 4 digits of the account number are kept; names and addresses are not read.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from ..models.money import round_to_minor

MONTHS = (
    "January February March April May June July August September October November December"
).split()
_DATE = re.compile(r"\b(\d{1,2}) (" + "|".join(MONTHS) + r") (\d{4})\b")
_AMOUNT = r"(-?[\d']+\.\d{2})"
_UNITS = re.compile(
    r"(achat de parts|vente de parts|r\S{1,3}investissement)\s+([\d.]+)\s+x\s+(UBS .*?)\s+"
    + _AMOUNT
)
_PAYMENT = re.compile(r"entr\S{1,3}e de paiement\s+" + _AMOUNT)
_FEE = re.compile(r"frais d'administration (\d\d\.\d\d\.\d{4}) - (\d\d\.\d\d\.\d{4})\s+" + _AMOUNT)
_DISTRIBUTION = re.compile(r"distribution (UBS .*?) - ([\d.]+) x ([\d.]+)\s+" + _AMOUNT)
_TRANSFER = re.compile(r"(?:solde report\S*|transfert 3a\b.*?)\s+" + _AMOUNT)
_TWO_YEARS = "Current year and last 2 years"
_INTEREST = re.compile(r"int\S{1,3}r\S{1,3}ts\s+" + _AMOUNT)
_ACCOUNT = re.compile(r"Account no\.\s*[A-Z]*(\d{4,})")
_BALANCE = re.compile(r"CHF\s+" + _AMOUNT + r"\s+Account no\.")
_CREATED = re.compile(r"Created on\s+(\d\d\.\d\d\.\d{4})")
_NOISE = re.compile(
    r"\b(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|Purchase|Sale|"
    r"Reinvestment|Dividend|Credit)\b"
)
KINDS = {"achat de parts": "purchase", "vente de parts": "sale"}


def _minor(text: str) -> int:
    return round_to_minor(Decimal(text.replace("'", "")))[0]


def _fund(text: str) -> str:
    """The fund's name without the page's noise (weekdays, labels); its class letter (the
    last word, such as Q or U) is kept: it tells the share classes apart."""
    return " ".join(_NOISE.sub(" ", text).split())


@dataclass(frozen=True)
class UnitsTrade:
    day: date
    kind: str  # purchase, sale or reinvestment
    fund: str  # the name as the list gives it
    units: Decimal  # positive; a sale removes them
    amount_minor: int  # as listed: negative for a purchase or reinvestment

    @property
    def change(self) -> Decimal:
        return -self.units if self.kind == "sale" else self.units


@dataclass
class Pillar3aList:
    sub_account: str  # the account number's last 4 digits
    created: date
    cash_minor: int  # the account's cash ("Current balance")
    trades: list[UnitsTrade] = field(default_factory=list)
    payments: list[tuple[date, int]] = field(default_factory=list)
    fees: list[tuple[date, int]] = field(default_factory=list)
    distributions: list[tuple[date, str, int]] = field(default_factory=list)
    interest: list[tuple[date, int]] = field(default_factory=list)
    transfers: list[tuple[date, int]] = field(default_factory=list)  # into the 3a, not paid
    start: date | None = None  # the list's first day ("current year and last 2 years")

    def flows(self) -> list[tuple[date, str, int, str]]:
        """For the year-on-year split (``account_flows``): (day, kind, amount, label). The
        payments and transfers in are money in; distributions and interest are market."""
        found = [(d, "money in", a, "payment in") for d, a in self.payments]
        found += [(d, "money in", a, "transfer in") for d, a in self.transfers]
        found += [(d, "distribution", a, f"distribution {f}") for d, f, a in self.distributions]
        found += [(d, "distribution", a, "interest") for d, a in self.interest]
        return sorted(found)

    @property
    def period(self) -> tuple[date, date]:
        days = [d for d, *_ in self.flows()] + [t.day for t in self.trades]
        return (self.start or (min(days) if days else self.created), self.created)

    def funds(self) -> list[str]:
        return sorted({t.fund for t in self.trades} | {d[1] for d in self.distributions})


def parse_pillar3a_list(text: str) -> Pillar3aList:
    flat = " ".join(text.replace("\u00a0", " ").split())
    account = _ACCOUNT.search(flat)
    created = _CREATED.search(flat)
    balance = _BALANCE.search(flat)
    if account is None or created is None:
        raise ValueError("not a UBS 3a account transaction list (no account number or date)")
    found = Pillar3aList(
        account.group(1)[-4:],
        datetime.strptime(created.group(1), "%d.%m.%Y").date(),
        _minor(balance.group(1)) if balance else 0,
    )
    dates = list(_DATE.finditer(flat))
    for index, match in enumerate(dates):
        day = datetime.strptime(f"{match.group(1)} {match.group(2)} {match.group(3)}", "%d %B %Y")
        end = dates[index + 1].start() if index + 1 < len(dates) else len(flat)
        part = flat[match.end() : end]
        for m in _UNITS.finditer(part):
            kind = KINDS.get(m.group(1), "reinvestment")
            found.trades.append(
                UnitsTrade(
                    day.date(), kind, _fund(m.group(3)), Decimal(m.group(2)), _minor(m.group(4))
                )
            )
        found.payments += [(day.date(), _minor(m.group(1))) for m in _PAYMENT.finditer(part)]
        found.fees += [(day.date(), _minor(m.group(3))) for m in _FEE.finditer(part)]
        found.distributions += [
            (day.date(), _fund(m.group(1)), _minor(m.group(4)))
            for m in _DISTRIBUTION.finditer(part)
        ]
        found.interest += [(day.date(), _minor(m.group(1))) for m in _INTEREST.finditer(part)]
        found.transfers += [(day.date(), _minor(m.group(1))) for m in _TRANSFER.finditer(part)]
    if _TWO_YEARS in flat:
        found.start = date(found.created.year - 2, 1, 1)
    return found


def read_pillar3a_list(path: Path) -> Pillar3aList:
    from pypdf import PdfReader

    return parse_pillar3a_list("\n".join(p.extract_text() for p in PdfReader(path).pages))


def same_fund(listed: str, name: str) -> bool:
    """The list's fund is the app's instrument: the same name, ignoring case, spaces and a
    name the app keeps shorter."""

    def norm(text: str) -> str:
        return " ".join(text.lower().replace("-", " ").split())

    a, b = norm(listed), norm(name)
    return bool(a and b) and (a == b or a.startswith(b) or b.startswith(a))
