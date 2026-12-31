"""Read the UBS equity portal export ``PortfolioDetails.csv`` (plan "Equity Plus").

The file starts with a preamble that holds the participant's name and user ID: everything
above the column header row is skipped and never stored, except the export date.

Row classification (ROADMAP.md section 5):

- ``shares`` + ``Purchase``: a monthly purchase (whole shares, price = cost basis);
- ``restricted stock units`` + ``Award`` granted on the date of a purchase of the same plan
  year, for 1/3 of it: the matching award of that purchase;
- any other ``restricted stock units`` + ``Award``: a dividend equivalent;
- ``shares`` + ``Award``: whole shares delivered at vesting (net of withholding).

An award with nothing outstanding is vested if its vesting date has passed on the export
date, forfeited otherwise.

The shares held on the export date are the outstanding plus available quantities of the
``shares`` rows (purchases and deliveries; restricted stock units are not shares yet): valued
at the Yahoo share price, they give the balance of the shares account.
"""

import csv
import io
import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ..models.equity_plan import AwardKind, AwardStatus, matching_quantity

HEADER_FIRST = "Participation / Performance year"
INSTRUMENT_ID = "UBSG"
INSTRUMENT_NAME = "UBS Group AG registered share"
# The portal has renamed this column; any of these names is accepted.
PRICE_COLUMNS = ("Strike or acquisition price", "Strike price / Cost basis")
_NAMESPACE = uuid.UUID("0b8f7a43-3c7e-4f0e-9a51-6e2d8f9b1c27")


@dataclass(frozen=True)
class StagedPurchase:
    id: str
    plan_year: int
    purchase_date: date
    quantity: int
    price: Decimal
    restriction_date: date
    outstanding_quantity: int


@dataclass(frozen=True)
class StagedAward:
    id: str
    plan_year: int
    kind: AwardKind
    purchase_id: str | None
    quantity: Decimal
    outstanding_quantity: Decimal
    grant_date: date
    vest_date: date
    status: AwardStatus


@dataclass
class EquityImport:
    source_file: str
    export_date: date | None = None
    market_price: Decimal | None = None
    purchases: list[StagedPurchase] = field(default_factory=list)
    awards: list[StagedAward] = field(default_factory=list)
    issues: list[tuple[str, str]] = field(default_factory=list)  # (severity, message)
    held_shares: Decimal = Decimal(0)

    @property
    def errors(self) -> list[str]:
        return [message for severity, message in self.issues if severity == "error"]


def _date(text: str) -> date:
    return datetime.strptime(text.strip(), "%d %b %Y").date()


def _decimal(text: str) -> Decimal:
    cleaned = re.sub(r"(?i)chf|[\s',]", "", text or "")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        raise ValueError(f"{text!r} is not a number") from None


def _stable_id(*parts: object) -> str:
    return str(uuid.uuid5(_NAMESPACE, "|".join(str(p) for p in parts)))


def parse_portfolio_details(text: str, source_file: str = "") -> EquityImport:
    staged = EquityImport(source_file)
    lines = text.lstrip("﻿").splitlines()
    header_at = next((i for i, line in enumerate(lines) if line.startswith(HEADER_FIRST)), None)
    if header_at is None:
        staged.issues.append(("error", f"No {HEADER_FIRST!r} header: not a portfolio export."))
        return staged
    # The preamble is only searched for a date ("25 Oct 2026, 14:03:11 CET"); nothing else
    # in it is read.
    for line in lines[:header_at]:
        match = re.search(r"\b(\d{1,2} [A-Z][a-z]{2} \d{4})\b", line)
        if match:
            staged.export_date = _date(match.group(1))
            break

    reader = csv.DictReader(io.StringIO("\n".join(lines[header_at:])))
    columns = reader.fieldnames or []
    price_column = next((c for c in PRICE_COLUMNS if c in columns), None)
    if price_column is None:
        staged.issues.append(
            ("error", f"No purchase price column: expected one of {', '.join(PRICE_COLUMNS)}.")
        )
        return staged
    raw_awards: list[dict[str, str]] = []
    for number, row in enumerate(reader, start=header_at + 2):
        if not (row.get(HEADER_FIRST) or "").strip():
            continue
        try:
            plan_year = int(row[HEADER_FIRST])
            granted = _date(row["Grant / Allocation date"])
            vest = _date(row["Vesting date"])
            allocated = _decimal(row["Allocated quantity"])
            outstanding = _decimal(row["Outstanding quantity"])
            available = _decimal(row.get("Available quantity") or "0")
            market = row.get("Market price") or ""
            if market.strip() and staged.market_price is None:
                staged.market_price = _decimal(market)
        except (KeyError, ValueError) as error:
            staged.issues.append(("error", f"Line {number}: {error}."))
            continue
        kind = (row.get("Instrument type") or "").strip().lower()
        contribution = (row.get("Contribution type") or "").strip().lower()
        if kind == "shares":
            staged.held_shares += outstanding + available
        if kind == "shares" and contribution == "purchase":
            try:
                price = _decimal(row[price_column])
                restriction = _date(row["Restriction date"])
            except (KeyError, ValueError) as error:
                staged.issues.append(("error", f"Line {number}: {error}."))
                continue
            if allocated != allocated.to_integral_value():
                staged.issues.append(("error", f"Line {number}: a purchase of {allocated}."))
                continue
            staged.purchases.append(
                StagedPurchase(
                    id=_stable_id("purchase", plan_year, granted),
                    plan_year=plan_year,
                    purchase_date=granted,
                    quantity=int(allocated),
                    price=price,
                    restriction_date=restriction,
                    outstanding_quantity=int(outstanding),
                )
            )
        elif contribution == "award" and kind in ("restricted stock units", "shares"):
            raw_awards.append(row)
        else:
            staged.issues.append(
                ("warning", f"Line {number}: {kind!r} / {contribution!r} not recognised.")
            )

    purchases = {(p.plan_year, p.purchase_date): p for p in staged.purchases}
    matched: set[str] = set()
    occurrence: dict[tuple, int] = {}
    as_of = staged.export_date or date.today()
    for row in raw_awards:
        plan_year = int(row[HEADER_FIRST])
        granted = _date(row["Grant / Allocation date"])
        vest = _date(row["Vesting date"])
        quantity = _decimal(row["Allocated quantity"])
        outstanding = _decimal(row["Outstanding quantity"])
        purchase = purchases.get((plan_year, granted))
        is_rsu = (row.get("Instrument type") or "").strip().lower() != "shares"
        if not is_rsu:
            kind = AwardKind.DELIVERY
        elif (
            purchase is not None
            and purchase.id not in matched
            and quantity == matching_quantity(purchase.quantity)
        ):
            kind = AwardKind.MATCH
            matched.add(purchase.id)
        else:
            kind = AwardKind.DIVIDEND_EQUIVALENT
        if outstanding > 0:
            status = AwardStatus.UNVESTED
        elif vest <= as_of:
            status = AwardStatus.VESTED
        else:
            status = AwardStatus.FORFEITED
        key = (kind, plan_year, granted)
        occurrence[key] = occurrence.get(key, 0) + 1
        staged.awards.append(
            StagedAward(
                id=_stable_id("award", kind.value, plan_year, granted, occurrence[key]),
                plan_year=plan_year,
                kind=kind,
                purchase_id=purchase.id if kind == AwardKind.MATCH and purchase else None,
                quantity=quantity,
                outstanding_quantity=outstanding,
                grant_date=granted,
                vest_date=vest,
                status=status,
            )
        )
    unmatched = [p for p in staged.purchases if p.id not in matched]
    if unmatched:
        staged.issues.append(
            ("warning", f"{len(unmatched)} purchase(s) without a matching award of 1/3.")
        )
    if staged.market_price is None:
        staged.issues.append(("warning", "No market price in the export."))
    return staged


def read_portfolio_details(path: Path) -> EquityImport:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    return parse_portfolio_details(text, path.name)
