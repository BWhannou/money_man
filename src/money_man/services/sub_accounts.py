"""Accounts kept as sub-accounts at the bank (the UBS 3a): the monthly increments from the
standing order, and the yearly check of the bank's transaction lists (docs/pillar3a.md)."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from ..data.pillar3a_import import Pillar3aList, same_fund
from ..data.repository import Repository
from ..data.sub_account_store import CASH_ID
from ..engine.fixed_costs import SAVING
from ..engine.sub_accounts import FundCheck, Increment, PurchaseCheck, increments
from ..models.month import Month


def _price_reader(repository: Repository, instrument_ids: list[str]):
    history = repository.price_history(instrument_ids)

    def price_on(instrument_id: str, day: date) -> Decimal | None:
        before = [p for d, p in history.get(instrument_id, []) if d <= day]
        return before[-1] if before else None

    return price_on


def _rule(repository: Repository, account_id: str) -> dict[str, Decimal]:
    return {
        p.instrument_id: p.target_weight
        for p in repository.list_positions(account_id)
        if p.target_weight and p.instrument_id and p.instrument_id != CASH_ID
    }


def _payments(repository: Repository, account_id: str, start: Month, end: Month):
    """(month paid, centimes) of the standing orders into the account."""
    found = []
    for cost in repository.fixed_costs():
        if cost.kind != SAVING or cost.target_account_id != account_id:
            continue
        for month in start.until(end):
            if cost.due(month):
                found.append((month, cost.amount_minor))
    return found


def due_increments(
    repository: Repository, account_id: str, today: date, after: Month | None = None
) -> tuple[list[Increment], Month] | None:
    """The purchases estimated since ``after`` (default: the last applied month); None when
    the account has never been checked."""
    checked_on, applied, _ = repository.sub_account_state(account_id)
    start = after or applied or (Month.of(checked_on) if checked_on else None)
    if start is None:
        return None
    weights = _rule(repository, account_id)
    paid = _payments(repository, account_id, start, Month.of(today))
    return increments(paid, weights, _price_reader(repository, list(weights)), start, today)


def apply_due_increments(repository: Repository, today: date | None = None) -> int:
    """Add the units of the standing orders' purchases due by today, in every account kept
    as sub-accounts (at the app's start). Returns how many purchases were added."""
    day = today or date.today()
    added = 0
    for account_id in repository.sub_account_ids():
        _, applied, receiving = repository.sub_account_state(account_id)
        found = due_increments(repository, account_id, day)
        if found is None or receiving is None:
            continue
        items, reached = found
        if items or (applied is not None and reached != applied):
            added += repository.apply_increments(account_id, items, reached, receiving)
    return added


@dataclass(frozen=True)
class ListCheck:
    listed: Pillar3aList
    funds: list[FundCheck]
    purchases: list[PurchaseCheck]  # since the last check
    since: date | None  # the last check (None: the first one)
    paid_in_minor: int  # payments in since then
    fees_minor: int  # administration fees since then (negative)
    distributions_minor: int  # since then

    @property
    def unknown(self) -> list[FundCheck]:
        return [f for f in self.funds if f.instrument_id is None]


@dataclass(frozen=True)
class AccountCheck:
    account_id: str
    lists: list[ListCheck]
    receiving: str  # the sub-account the standing order goes to

    @property
    def flows(self) -> list[tuple[date, str, int, str]]:
        """Every list's money in and market items, for the Overview's year-on-year split."""
        return sorted(f for c in self.lists for f in c.listed.flows())

    @property
    def period(self) -> tuple[date, date]:
        """The days every list covers."""
        return (
            max(c.listed.period[0] for c in self.lists),
            min(c.listed.period[1] for c in self.lists),
        )

    def money_in_by_year(self) -> dict[int, int]:
        found: dict[int, int] = {}
        for day, kind, amount, _ in self.flows:
            if kind == "money in":
                found[day.year] = found.get(day.year, 0) + amount
        return found


def check_lists(
    repository: Repository, account_id: str, lists: list[Pillar3aList], today: date | None = None
) -> AccountCheck:
    """Compare the lists with the account: per sub-account and fund, the units confirmed last
    time + the list's trades since = the units the list implies, against the app's."""
    checked_on, _, receiving = repository.sub_account_state(account_id)
    stored = repository.sub_account_units(account_id)
    positions = [p for p in repository.list_positions(account_id) if p.instrument_id != CASH_ID]
    first = not stored
    results: list[ListCheck] = []
    for listed in lists:
        since = checked_on
        trades = [t for t in listed.trades if since is None or t.day > since]
        names: dict[str | None, str] = {}
        traded: dict[str | None, Decimal] = {}
        unknown: dict[str, Decimal] = {}
        for fund in listed.funds():
            match = next((p for p in positions if same_fund(fund, p.name or "")), None)
            change = sum((t.change for t in trades if t.fund == fund), Decimal(0))
            if match is None:
                unknown[fund] = change
                continue
            names[match.instrument_id] = match.name or match.instrument_id
            traded[match.instrument_id] = traded.get(match.instrument_id, Decimal(0)) + change
        for sub, instrument_id in stored:
            if sub == listed.sub_account and instrument_id != CASH_ID:
                traded.setdefault(instrument_id, Decimal(0))
                names.setdefault(
                    instrument_id,
                    next((p.name for p in positions if p.instrument_id == instrument_id), None)
                    or instrument_id,
                )
        app_units = {p.instrument_id: p.quantity for p in positions}
        funds: list[FundCheck] = []
        for instrument_id, change in traded.items():
            if instrument_id is None:
                continue
            if first:  # the first check: the app's units are the starting point
                app = app_units.get(instrument_id, Decimal(0))
                funds.append(
                    FundCheck(
                        listed.sub_account,
                        instrument_id,
                        names[instrument_id],
                        app,
                        Decimal(0),
                        app,
                    )
                )
                continue
            now, checked = stored.get((listed.sub_account, instrument_id), (Decimal(0), Decimal(0)))
            funds.append(
                FundCheck(
                    listed.sub_account, instrument_id, names[instrument_id], checked, change, now
                )
            )
        funds += [
            FundCheck(listed.sub_account, None, fund, Decimal(0), change, Decimal(0))
            for fund, change in unknown.items()
        ]
        results.append(
            ListCheck(
                listed,
                funds,
                [] if first else _purchases(repository, account_id, listed, since, today),
                since,
                sum(a for d, a in listed.payments if since is None or d > since),
                sum(a for d, a in listed.fees if since is None or d > since),
                sum(a for d, _, a in listed.distributions if since is None or d > since),
            )
        )
    if receiving is None:  # the sub-account the last payment went into
        dated = [
            (max(d for d, _ in c.listed.payments), c.listed.sub_account)
            for c in results
            if c.listed.payments
        ]
        receiving = max(dated)[1] if dated else (results[0].listed.sub_account if results else "")
    return AccountCheck(account_id, results, receiving)


def _purchases(
    repository: Repository,
    account_id: str,
    listed: Pillar3aList,
    since: date | None,
    today: date | None,
) -> list[PurchaseCheck]:
    """Month by month since the last check: the app's estimated units against the bank's
    purchases (the receiving sub-account only)."""
    _, _, receiving = repository.sub_account_state(account_id)
    if since is None or listed.sub_account != receiving:
        return []
    found = due_increments(repository, account_id, today or listed.created, Month.of(since))
    estimated: dict[Month, Decimal] = {}
    for item in found[0] if found else []:
        month = Month.of(item.day)
        estimated[month] = estimated.get(month, Decimal(0)) + item.units
    bought: dict[Month, Decimal] = {}
    for t in listed.trades:
        if t.kind == "purchase" and t.day > since:
            month = Month.of(t.day)
            bought[month] = bought.get(month, Decimal(0)) + t.units
    return [
        PurchaseCheck(month, estimated.get(month), bought.get(month))
        for month in sorted(set(estimated) | set(bought), key=lambda m: m.index)
    ]
