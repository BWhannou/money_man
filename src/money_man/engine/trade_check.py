"""The bank's trades against the trades recorded in the app, once a year.

A bank trade matches a recorded trade of the same account and instrument, in the same
direction, within ``DAYS`` days, and either ``AMOUNT_MINOR`` of the amount (the bank's units
x price against what was typed) or the same number of units (typed before the price was
known). Each recorded trade matches one bank trade at most, the
nearest in date first. A recorded trade of the list's last ``DAYS`` days that the bank does
not have is pending (the bank books a few days later), not extra: it is never removed.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

DAYS = 7  # an order placed on Monday, typed in on its booking day
AMOUNT_MINOR = 100  # CHF 1: units x price against a rounded amount


@dataclass(frozen=True)
class BankTrade:
    trade_date: date
    instrument_id: str | None  # None: the bank's security is not an instrument of the app
    cash_minor: int  # + bought, - sold
    units: Decimal  # + bought, - sold
    label: str  # for the preview
    isin: str = ""
    name: str = ""  # the bank's name of the security


@dataclass(frozen=True)
class RecordedTrade:
    id: str
    trade_date: date
    instrument_id: str
    cash_minor: int
    units: Decimal | None = None


@dataclass
class TradeCheck:
    matched: list[tuple[BankTrade, RecordedTrade]] = field(default_factory=list)
    missing: list[BankTrade] = field(default_factory=list)  # at the bank, not in the app
    extra: list[RecordedTrade] = field(default_factory=list)  # in the app, not at the bank
    pending: list[RecordedTrade] = field(default_factory=list)  # too recent to be booked

    @property
    def bank_minor(self) -> int:
        return sum(b.cash_minor for b, _ in self.matched) + sum(b.cash_minor for b in self.missing)

    @property
    def differing(self) -> list[tuple[BankTrade, RecordedTrade]]:
        """Matched, but not to the centime: the bank's amount is right."""
        return [(b, r) for b, r in self.matched if b.cash_minor != r.cash_minor]

    @property
    def recorded_minor(self) -> int:
        return sum(r.cash_minor for _, r in self.matched) + sum(
            r.cash_minor for r in self.extra + self.pending
        )


def check_trades(
    bank: Sequence[BankTrade],
    recorded: Sequence[RecordedTrade],
    booked_until: date | None = None,
) -> TradeCheck:
    """``booked_until``: the list's last day; the recorded trades of its last ``DAYS`` days
    without a bank trade are pending."""
    check = TradeCheck()
    left = list(recorded)
    for b in sorted(bank, key=lambda t: t.trade_date):
        candidates = [
            r
            for r in left
            if r.instrument_id == b.instrument_id
            and (r.cash_minor > 0) == (b.cash_minor > 0)
            and abs((r.trade_date - b.trade_date).days) <= DAYS
            and (abs(r.cash_minor - b.cash_minor) <= AMOUNT_MINOR or r.units == b.units)
        ]
        if not candidates:
            check.missing.append(b)
            continue
        best = min(
            candidates,
            key=lambda r: (
                abs((r.trade_date - b.trade_date).days),
                abs(r.cash_minor - b.cash_minor),
                r.id,
            ),
        )
        left.remove(best)
        check.matched.append((b, best))
    left.sort(key=lambda r: r.trade_date)
    recent = booked_until - timedelta(days=DAYS) if booked_until is not None else None
    check.pending = [r for r in left if recent is not None and r.trade_date > recent]
    check.extra = [r for r in left if r not in check.pending]
    return check
