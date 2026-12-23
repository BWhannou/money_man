"""Spent on trips and one-offs through Revolut and Wise, estimated without their statements
(docs/cash_flow.md). Between two balance sheets:

    change of Boursorama and Revolut = sent to Wise + Revolut top-ups + SCPI distributions
                                       - (loan + trips + back to UBS)

so the trips are what is missing. One balance sheet a month gives one figure a month: a
period belongs to the month it ends in. The balances are typed by hand and money can arrive
unseen, so a month can come out negative; the next ones make up for it.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta

from ..data.repository import CARRIED, Repository
from ..engine.loan import schedule
from ..models.money import round_to_minor
from ..models.month import Month
from .cash_projection import LOAN_ACCOUNT_KEY

EVERYDAY_TYPES = ("cash", "savings", "credit_card")


@dataclass(frozen=True)
class TripPeriod:
    """After ``start`` up to and including ``end``."""

    start: date
    end: date
    sent_minor: int = 0  # Revolut top-ups and Wise
    back_minor: int = 0  # from Revolut to the UBS account
    scpi_minor: int = 0
    loan_minor: int = 0
    recorded_minor: int = 0  # Transfers from an investment (+) or into one (-)
    change_minor: int = 0  # of the Boursorama and Revolut balances

    @property
    def trips_minor(self) -> int:
        return (
            self.sent_minor
            + self.scpi_minor
            + self.recorded_minor
            - self.loan_minor
            - self.back_minor
            - self.change_minor
        )


def covered(periods: Iterable[tuple[date, date]], start: date, end: date) -> bool:
    """Every day from ``start`` to ``end`` is in one of ``periods`` (together, not one alone)."""
    reached = start - timedelta(days=1)
    for first, last in sorted(periods):
        if first > reached + timedelta(days=1):
            break
        reached = max(reached, last)
    return reached >= end


def through_accounts(repository: Repository) -> set[str]:
    """Boursorama (the account paying the SCPI loan) and the Revolut accounts."""
    paying = repository.get_setting(LOAN_ACCOUNT_KEY)
    return {
        a.id
        for a in repository.list_accounts()
        if a.id == paying
        or (
            a.account_type in ("cash", "savings")
            and any(name in a.name.lower() for name in ("revolut", "boursorama"))
        )
    }


def _balances(repository: Repository, accounts: set[str]) -> list[tuple[date, int]]:
    """Their total on each balance sheet where all of them were updated (a carried amount is
    the previous one repeated, not a balance)."""
    totals: dict[date, int] = {}
    carried: set[date] = set()
    for row in repository.entry_rows():
        if row.account_id not in accounts:
            continue
        totals[row.snapshot_date] = totals.get(row.snapshot_date, 0) + row.amount_minor
        if row.source == CARRIED:
            carried.add(row.snapshot_date)
    return sorted((day, total) for day, total in totals.items() if day not in carried)


def _late_cards(repository: Repository, day: date) -> list[tuple[str, date]]:
    """The cards paying into Revolut whose statements stop before ``day``, with their end."""
    coverage = repository.statement_coverage()
    names = {a.id: a.name for a in repository.list_accounts()}
    ends = {i: max(end for _, end in coverage[i]) for i in repository.top_up_cards() & {*coverage}}
    return sorted((names.get(i, "card"), end) for i, end in ends.items() if end < day)


def balance_sheet_day(repository: Repository, month: Month) -> date | None:
    """The month's last balance sheet with Boursorama and Revolut updated: the day both UBS
    statements must reach. None without one, or without such accounts."""
    accounts = through_accounts(repository)
    days = [day for day, _ in _balances(repository, accounts) if day in month] if accounts else []
    return max(days, default=None)


def missing_for(repository: Repository, month: Month) -> str | None:
    """What to warn about ``month``'s trips: not computed without a balance sheet, estimated
    without all the data when a statement stops too early. None when all is there, or when the
    user does not follow them (no such account, or no cash account statement up to then)."""
    statements = repository.ubs_account_periods()
    if (
        not statements
        or not through_accounts(repository)
        or month.last_day < min(start for start, _ in statements)
    ):
        return None
    day = balance_sheet_day(repository, month)
    if day is None:
        return "not computed: no balance sheet with Boursorama and Revolut updated in the month"
    late = []
    if not covered(statements, month.first_day, day):
        end = max(end for _, end in statements)
        late.append(
            f"the UBS cash account statement stops on {end}"
            if end < day
            else "the UBS cash account statements leave days out"
        )
    late += [f"the {name} statement stops on {end}" for name, end in _late_cards(repository, day)]
    if not late:
        return None
    return (
        f"estimated without all the data: {' and '.join(late)}, before the balance sheet of {day}"
    )


def trip_periods(repository: Repository, month: Month) -> list[TripPeriod]:
    """The periods ending in ``month``, from the first UBS cash account statement on (it has
    the Wise payments and the money back). A statement that stops too early does not hide the
    estimate: what it lacks counts as 0, and ``missing_for`` warns. Without a Boursorama or
    Revolut account: the month, when the statements cover it."""
    accounts = through_accounts(repository)
    statements = repository.ubs_account_periods()
    if not statements:
        return []
    if accounts:
        sheets = _balances(repository, accounts)
        spans = [
            (start, end, after - before)
            for (start, before), (end, after) in zip(sheets, sheets[1:], strict=False)
            if end in month and start + timedelta(days=1) >= min(first for first, _ in statements)
        ]
    else:
        whole = covered(statements, month.first_day, month.last_day)
        spans = [(month.first_day - timedelta(days=1), month.last_day, 0)] if whole else []
    if not spans:
        return []
    moves = repository.revolut_and_wise()
    receipts = [(r.receipt_date, r.chf_minor) for r in repository.income_receipts()]
    instalments = []
    for loan in repository.loans():
        quote = repository.fx_rate(loan.currency)
        if quote is not None:
            instalments += [
                (
                    row.due_date,
                    round_to_minor((row.interest + row.insurance) * quote[0])[0]
                    + round_to_minor(row.principal * quote[0])[0],
                )
                for row in schedule(loan.terms)
                if not row.deferred
            ]
    types = {a.id: a.account_type for a in repository.list_accounts()}
    recorded = []
    for t in repository.list_transfers():
        # Between everyday accounts the statements already have it (a top-up, money back).
        if t.to_account_id in accounts and types.get(t.from_account_id) not in EVERYDAY_TYPES:
            recorded.append((t.transfer_date, t.amount_minor))
        if t.from_account_id in accounts and types.get(t.to_account_id) not in EVERYDAY_TYPES:
            recorded.append((t.transfer_date, -t.amount_minor))

    def total(rows: Iterable[tuple[date, int]], start: date, end: date) -> int:
        return sum(amount for day, amount in rows if start < day <= end)

    return [
        TripPeriod(
            start,
            end,
            total([(d, a) for d, kind, a in moves if kind != "back"], start, end),
            total([(d, a) for d, kind, a in moves if kind == "back"], start, end),
            total(receipts, start, end),
            total(instalments, start, end),
            total(recorded, start, end),
            change,
        )
        for start, end, change in spans
    ]
