"""Read Revolut account statements: one file per currency, together one account in CHF.

- Every currency is converted at the user's own exchange rates: an exchange appears in two
  files, once on each side, at the same second. A row takes the rate of the nearest exchange
  of its currency; a currency bought with EUR goes through EUR.
- Exchanges are not imported (they move nothing). One found on one side only is reported: a
  file is missing, or the money went into a savings pot or a cash fund.
- The user's own money (top-ups by card, transfers to and from the user's own name, savings
  and investments) is set aside. Money to or from anyone else is left to sort.
- Card payments, cash withdrawals and fees are spending; a fee is its own row.

A row is known again by its original amount and time, not by its CHF amount: another export
may have a nearer exchange, and so another rate.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from ..engine.card_categories import (
    CASH_WITHDRAWAL,
    REVOLUT_FEE,
    REVOLUT_PLAN,
    REVOLUT_TRANSFER,
)
from ..models.money import round_to_minor
from .statement_import import INFLOW, OUTFLOW, Statement, StatementRow, _amount, _clean

HOME = "CHF"
SMALL = Decimal(5)  # the rate of a smaller exchange is distorted by its rounding
_OWN = re.compile(
    r"(?i)^top-up by|\b(pocket|vault|savings?|investment account|cash funds?)\b|^balance migration"
)
_PARTY = re.compile(r"(?i)^(?:payment from|transfer from|(?:swift )?transfer to|from|to)\s+(.+)$")
_PERIOD = re.compile(r"(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})")


@dataclass(frozen=True)
class Record:
    """One completed row of a file, in its own currency."""

    at: datetime
    done: datetime
    kind: str
    currency: str
    amount: Decimal
    fee: Decimal
    description: str
    left: Decimal | None  # the balance after it


@dataclass
class Contents:
    """What the files hold together."""

    records: list[Record] = field(default_factory=list)
    balances: dict[str, tuple[datetime, Decimal]] = field(default_factory=dict)  # the last ones
    others: Counter[str] = field(default_factory=Counter)  # rows of another product
    skipped: Counter[str] = field(default_factory=Counter)  # rows not final, by state


def _words(name: str) -> frozenset[str]:
    plain = unicodedata.normalize("NFKD", name)
    text = "".join(c for c in plain if not unicodedata.combining(c)).casefold()
    return frozenset(re.findall(r"[^\W\d_]+", text))


def same_person(name: str, other: str) -> bool:
    """One name has every word of the other, two at least: a first name may be left out, but
    a shared surname is not enough."""
    a, b = _words(name), _words(other)
    return min(len(a), len(b)) >= 2 and (a <= b or b <= a)


def _party(description: str) -> str | None:
    if _OWN.search(description):
        return None
    match = _PARTY.match(description)
    return match.group(1) if match else None


def guess_own_name(records: Iterable[Mapping[str, Any]]) -> str:
    """The name money most often comes from or goes to: the user's own, to be confirmed."""
    names = Counter(
        party
        for r in records
        if _clean(r.get("Type")).upper() in ("TOPUP", "TRANSFER")
        and (party := _party(_clean(r.get("Description"))))
    )
    totals = {n: sum(c for other, c in names.items() if same_person(n, other)) for n in names}
    if not totals or max(totals.values()) < 2:
        return ""
    return max(totals, key=lambda n: (totals[n], len(_words(n)), n)).title()


def _role(kind: str, description: str, own_name: str) -> tuple[str | None, bool]:
    """(the type kept with the row, set aside as the user's own money)."""
    if kind == "ATM":
        return CASH_WITHDRAWAL, False
    if kind in ("TOPUP", "TRANSFER"):
        party = _party(description)
        own = bool(_OWN.search(description)) or bool(party and same_person(party, own_name))
        return REVOLUT_TRANSFER, own
    if kind in ("CHARGE", "FEE"):
        return (REVOLUT_PLAN if "plan" in description.lower() else REVOLUT_FEE), False
    return None, False


def _moment(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value.replace(microsecond=0)
    return datetime.fromisoformat(_clean(value))


Point = tuple[datetime, Decimal]
Pair = tuple[Record, Record]


def _pair(records: list[Record]) -> tuple[list[Pair], list[Record]]:
    """The exchanges with both sides found, and the sides alone."""
    waiting: dict[datetime, list[Record]] = {}
    pairs = []
    for r in records:
        if r.kind != "EXCHANGE":
            continue
        same = waiting.setdefault(r.at, [])
        other = next(
            (o for o in same if o.currency != r.currency and (o.amount < 0) != (r.amount < 0)),
            None,
        )
        if other is None:
            same.append(r)
        else:
            same.remove(other)
            pairs.append((other, r))
    return pairs, [r for rows in waiting.values() for r in rows]


def _nearest(points: list[Point], at: datetime) -> Decimal:
    return min(points, key=lambda p: abs(p[0] - at))[1]


def _new_rates(pairs: list[Pair], rates: Mapping[str, list[Point]]) -> dict[str, list[Point]]:
    """The rates of the currencies exchanged with CHF or with one already known."""
    found: dict[str, list[Point]] = {}
    for pair in pairs:
        for a, b in (pair, pair[::-1]):
            if b.currency == HOME or b.currency in rates or not b.amount:
                continue
            if a.currency == HOME:
                unit = Decimal(1)
            elif a.currency in rates:
                unit = _nearest(rates[a.currency], a.at)
            else:
                continue
            found.setdefault(b.currency, []).append((b.at, abs(a.amount / b.amount) * unit))
    return found


def _rates(pairs: list[Pair]) -> dict[str, list[Point]]:
    """Per currency, the CHF paid or received for one unit at each exchange."""
    big = [(a, b) for a, b in pairs if min(abs(a.amount), abs(b.amount)) >= SMALL]
    rates: dict[str, list[Point]] = {}
    for chosen in (big, pairs):  # the small ones only for a currency without another
        while found := _new_rates(chosen, rates):
            rates.update(found)
    return rates


def _period(files: list[tuple[str, set[str]]]) -> tuple[date, date] | None:
    """The days covered in every currency, from the files' names; None when one has none."""
    spans: dict[str, tuple[date, date]] = {}
    for name, currencies in files:
        match = _PERIOD.search(name)
        if match is None:
            return None
        start, end = (date.fromisoformat(d) for d in match.groups())
        for c in currencies:
            before = spans.get(c, (start, end))
            spans[c] = min(before[0], start), max(before[1], end)
    if not spans:
        return None
    start, end = max(s for s, _ in spans.values()), min(e for _, e in spans.values())
    return (start, end) if start <= end else None


def _record(r: Mapping[str, Any]) -> Record:
    """ValueError when a date or an amount cannot be read."""
    at = _moment(r.get("Started Date"))
    amount, fee = _amount(r.get("Amount")), _amount(r.get("Fee") or 0)
    left = _amount(r.get("Balance")) if _clean(r.get("Balance")) else None
    done = _moment(r.get("Completed Date") or r.get("Started Date"))
    kind = _clean(r.get("Type")).upper().replace("_", " ")
    if kind.startswith("CARD REFUND"):
        kind = "CARD REFUND"
    currency = _clean(r.get("Currency")).upper() or HOME
    return Record(at, done, kind, currency, amount, fee, _clean(r.get("Description")), left)


def _read(
    named: list[tuple[str, list[Mapping[str, Any]]]], product: str | None, statement: Statement
) -> Contents:
    """The completed rows of ``product``, each once; what cannot be read is reported."""
    contents = Contents()
    seen: dict[Record, int] = {}  # a row in two overlapping files -> the file that had it
    for index, (name, rows) in enumerate(named):
        for number, r in enumerate(rows, start=2):
            if not any(_clean(v) for v in r.values()):
                continue
            its_product = _clean(r.get("Product"))
            if product and its_product and its_product != product:
                contents.others[its_product] += 1
                continue
            state = _clean(r.get("State")).upper()
            if state != "COMPLETED":
                contents.skipped[state or "blank"] += 1
                continue
            try:
                record = _record(r)
            except ValueError as error:
                statement.add("error", f"{name} row {number}: {error}.".strip())
                continue
            if seen.setdefault(record, index) != index:
                continue
            contents.records.append(record)
            last = contents.balances.get(record.currency)
            if record.left is not None and (last is None or record.done >= last[0]):
                contents.balances[record.currency] = (record.done, record.left)
    return contents


def _chf(value: Decimal, currency: str, at: datetime, rates: Mapping[str, list[Point]]) -> int:
    rate = Decimal(1) if currency == HOME else _nearest(rates[currency], at)
    return round_to_minor(value * rate)[0]


def _statement_rows(
    r: Record, own_name: str, rates: Mapping[str, list[Point]]
) -> list[StatementRow]:
    """The row of a record, then the one of its fee; an exchange has only its fee."""
    kind, aside = _role(r.kind, r.description, own_name)
    parts = []  # value, text, type, set aside, which part
    if r.amount and r.kind != "EXCHANGE":
        parts.append((r.amount, r.description, kind, aside, ""))
    if r.fee:
        text = f"Fee: {r.description}" if r.amount else r.description
        fee_kind = kind if kind in (CASH_WITHDRAWAL, REVOLUT_PLAN) else REVOLUT_FEE
        parts.append((-r.fee, text, fee_kind, False, "fee"))
    found = []
    for value, text, its_kind, own, part in parts:
        minor = _chf(value, r.currency, r.at, rates)
        if not minor:
            continue
        known_by = (r.at.isoformat(), r.kind, r.currency, f"{value.normalize():f}")
        found.append(
            StatementRow(
                transaction_date=r.at.date(),
                amount_minor=abs(minor),
                direction=INFLOW if minor > 0 else OUTFLOW,
                description=text,
                counterparty=r.description or None,
                source_category=its_kind,
                excluded=own,
                identity="|".join(["revolut", *known_by, r.description.lower(), part]),
                original=None if r.currency == HOME else f"{r.currency} {abs(value):.2f}",
            )
        )
    return found


def _report(
    statement: Statement, contents: Contents, unknown: Counter[str], alone: list[Record]
) -> None:
    """What was left out, for the preview."""
    for name, count in contents.others.items():
        statement.add("info", f"{count} row(s) of the Revolut {name!r} product not read.")
    for state, count in contents.skipped.items():
        statement.add("info", f"{count} row(s) in state {state} skipped (not final).")
    for currency, count in unknown.items():
        statement.add(
            "warning",
            f"{count} row(s) in {currency} skipped: no exchange of {currency} found, so no rate. "
            "Pick the files of every currency together.",
        )
    if alone:
        listed = "; ".join(
            f"{r.at:%d.%m.%Y} {r.description} ({r.currency} {r.amount:.2f})"
            for r in sorted(alone, key=lambda r: r.at)[:6]
        )
        more = f"; and {len(alone) - 6} more" if len(alone) > 6 else ""
        statement.add(
            "warning",
            f"{len(alone)} exchange(s) without the other side: {listed}{more}. Either the file "
            "of a currency is missing, or the money went to or from Revolut savings or a cash "
            "fund. Not counted as spending.",
        )


def _chosen(products: Counter[str]) -> str | None:
    """The current account, else the product with the most rows."""
    if "Current" in products:
        return "Current"
    return products.most_common(1)[0][0] if products else None


def parse_revolut(
    files: Iterable[tuple[str, Iterable[Mapping[str, Any]]]],
    own_name: str | None = None,
    product: str | None = None,
) -> Statement:
    """``files``: (file name, its records). ``own_name``: None to guess it."""
    named = [(name, list(records)) for name, records in files]
    everything = [r for _, records in named for r in records]
    own = guess_own_name(everything) if own_name is None else own_name.strip()
    products = Counter(p for r in everything if (p := _clean(r.get("Product"))))
    chosen = product or _chosen(products)
    statement = Statement("", "revolut", products=tuple(sorted(products)), product=chosen)
    statement.own_name = own

    contents = _read(named, chosen, statement)
    pairs, alone = _pair(contents.records)
    rates = _rates(pairs)
    unknown: Counter[str] = Counter()
    for r in sorted(contents.records, key=lambda r: r.at):
        if r.currency != HOME and r.currency not in rates:
            unknown[r.currency] += 1
        else:
            statement.rows += _statement_rows(r, own, rates)

    statement.currencies = tuple(sorted({r.currency for r in contents.records}, key=_home_first))
    statement.source_file = (
        named[0][0]
        if len(named) == 1
        else f"Revolut, {len(named)} files: " + ", ".join(statement.currencies)
    )
    if contents.balances and not unknown:
        statement.balance_minor = sum(
            _chf(left, c, at, rates) for c, (at, left) in contents.balances.items()
        )
    held = [(name, {_clean(r.get("Currency")) or HOME for r in rows}) for name, rows in named]
    statement.covered = _period(held)
    _report(statement, contents, unknown, alone)
    return statement


def _home_first(currency: str) -> tuple[bool, str]:
    return currency != HOME, currency
