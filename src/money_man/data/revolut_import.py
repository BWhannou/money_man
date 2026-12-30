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


def _pair(records: list[dict[str, Any]]) -> tuple[list[tuple[dict, dict]], list[dict]]:
    """The exchanges with both sides found, and the sides alone."""
    waiting: dict[datetime, list[dict]] = {}
    pairs = []
    for r in records:
        if r["kind"] != "EXCHANGE":
            continue
        same = waiting.setdefault(r["at"], [])
        other = next(
            (
                o
                for o in same
                if o["currency"] != r["currency"] and (o["amount"] < 0) != (r["amount"] < 0)
            ),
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


def _rates(pairs: list[tuple[dict, dict]]) -> dict[str, list[Point]]:
    """Per currency, the CHF paid or received for one unit at each exchange."""
    big = [p for p in pairs if min(abs(p[0]["amount"]), abs(p[1]["amount"])) >= SMALL]
    rates: dict[str, list[Point]] = {}
    for chosen in (big, pairs):  # the small ones only for a currency without another
        while True:
            found: dict[str, list[Point]] = {}
            for pair in chosen:
                for a, b in (pair, pair[::-1]):
                    if b["currency"] == HOME or b["currency"] in rates or not b["amount"]:
                        continue
                    if a["currency"] == HOME:
                        unit = Decimal(1)
                    elif a["currency"] in rates:
                        unit = _nearest(rates[a["currency"]], a["at"])
                    else:
                        continue
                    rate = abs(a["amount"] / b["amount"]) * unit
                    found.setdefault(b["currency"], []).append((b["at"], rate))
            if not found:
                break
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


def parse_revolut(
    files: Iterable[tuple[str, Iterable[Mapping[str, Any]]]],
    own_name: str | None = None,
    product: str | None = None,
) -> Statement:
    """``files``: (file name, its records). ``own_name``: None to guess it."""
    named = [(name, list(records)) for name, records in files]
    everything = [r for _, records in named for r in records]
    own = guess_own_name(everything) if own_name is None else own_name.strip()
    products = Counter(_clean(r.get("Product")) for r in everything if _clean(r.get("Product")))
    chosen = product or ("Current" if "Current" in products else None)
    if chosen is None and products:
        chosen = products.most_common(1)[0][0]

    label = named[0][0] if len(named) == 1 else ""
    statement = Statement(label, "revolut", products=tuple(sorted(products)), product=chosen)
    statement.own_name = own
    skipped: Counter[str] = Counter()
    others: Counter[str] = Counter()
    seen: dict[tuple, int] = {}  # a row in two overlapping files -> the file that had it
    records: list[dict[str, Any]] = []
    balances: dict[str, tuple[datetime, Decimal]] = {}
    contents: list[tuple[str, set[str]]] = []
    for index, (name, raw) in enumerate(named):
        contents.append((name, {_clean(r.get("Currency")) or HOME for r in raw}))
        for number, r in enumerate(raw, start=2):
            if not any(_clean(v) for v in r.values()):
                continue
            its_product = _clean(r.get("Product"))
            if chosen and its_product and its_product != chosen:
                others[its_product] += 1
                continue
            state = _clean(r.get("State")).upper()
            if state != "COMPLETED":
                skipped[state or "blank"] += 1
                continue
            try:
                at = _moment(r.get("Started Date"))
                amount, fee = _amount(r.get("Amount")), _amount(r.get("Fee") or 0)
                balance = r.get("Balance")
                left = _amount(balance) if _clean(balance) else None
                done = _moment(r.get("Completed Date") or r.get("Started Date"))
            except ValueError as error:
                statement.add("error", f"{name} row {number}: {error}.".strip())
                continue
            currency = _clean(r.get("Currency")).upper() or HOME
            kind = _clean(r.get("Type")).upper().replace("_", " ")
            description = _clean(r.get("Description"))
            if kind.startswith("CARD REFUND"):
                kind = "CARD REFUND"
            exact = (at, done, kind, currency, amount, fee, description, left)
            if seen.setdefault(exact, index) != index:
                continue
            if left is not None and (currency not in balances or done >= balances[currency][0]):
                balances[currency] = (done, left)
            records.append(
                {
                    "at": at,
                    "kind": kind,
                    "currency": currency,
                    "amount": amount,
                    "fee": fee,
                    "description": description,
                }
            )

    pairs, alone = _pair(records)
    rates = _rates(pairs)
    unknown: Counter[str] = Counter()

    def chf(value: Decimal, currency: str, at: datetime) -> int:
        rate = Decimal(1) if currency == HOME else _nearest(rates[currency], at)
        return round_to_minor(value * rate)[0]

    def add(
        r: dict[str, Any],
        value: Decimal,
        description: str,
        kind: str | None,
        aside: bool = False,
        part: str = "",
    ) -> None:
        minor = chf(value, r["currency"], r["at"])
        if not minor:
            return
        statement.rows.append(
            StatementRow(
                transaction_date=r["at"].date(),
                amount_minor=abs(minor),
                direction=INFLOW if minor > 0 else OUTFLOW,
                description=description,
                counterparty=r["description"] or None,
                source_category=kind,
                excluded=aside,
                identity="|".join(
                    [
                        "revolut",
                        r["at"].isoformat(),
                        r["kind"],
                        r["currency"],
                        f"{value.normalize():f}",
                        r["description"].lower(),
                        part,
                    ]
                ),
                original=None if r["currency"] == HOME else f"{r['currency']} {abs(value):.2f}",
            )
        )

    for r in sorted(records, key=lambda r: r["at"]):
        if r["currency"] != HOME and r["currency"] not in rates:
            unknown[r["currency"]] += 1
            continue
        kind, aside = _role(r["kind"], r["description"], own)
        if r["amount"] and r["kind"] != "EXCHANGE":
            add(r, r["amount"], r["description"], kind, aside)
        if r["fee"]:
            fee_kind = kind if kind in (CASH_WITHDRAWAL, REVOLUT_PLAN) else REVOLUT_FEE
            text = r["description"] if not r["amount"] else f"Fee: {r['description']}"
            add(r, -r["fee"], text, fee_kind, part="fee")

    statement.currencies = tuple(sorted({r["currency"] for r in records}, key=_home_first))
    if not label:
        statement.source_file = f"Revolut, {len(named)} files: " + ", ".join(statement.currencies)
    if balances and not unknown:
        statement.balance_minor = sum(chf(left, c, at) for c, (at, left) in balances.items())
    period = _period(contents)
    if period:
        statement.covered = period
    for name, count in others.items():
        statement.add("info", f"{count} row(s) of the Revolut {name!r} product not read.")
    for state, count in skipped.items():
        statement.add("info", f"{count} row(s) in state {state} skipped (not final).")
    for currency, count in unknown.items():
        statement.add(
            "warning",
            f"{count} row(s) in {currency} skipped: no exchange of {currency} found, so no rate. "
            "Pick the files of every currency together.",
        )
    if alone:
        listed = "; ".join(
            f"{r['at']:%d.%m.%Y} {r['description']} ({r['currency']} {r['amount']:.2f})"
            for r in sorted(alone, key=lambda r: r["at"])[:6]
        )
        more = f"; and {len(alone) - 6} more" if len(alone) > 6 else ""
        statement.add(
            "warning",
            f"{len(alone)} exchange(s) without the other side: {listed}{more}. Either the file "
            "of a currency is missing, or the money went to or from Revolut savings or a cash "
            "fund. Not counted as spending.",
        )
    return statement


def _home_first(currency: str) -> tuple[bool, str]:
    return currency != HOME, currency
