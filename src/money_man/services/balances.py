"""Balances from the balance sheet: the latest of each account, the values per snapshot."""

from datetime import date

from ..data.repository import Repository
from ..models.account import AccountSide


def latest_balances(repository: Repository) -> dict[str, tuple[int, date]]:
    """Each account's most recent balance-sheet amount and its date."""
    latest: dict[str, tuple[int, date]] = {}
    for row in repository.entry_rows():
        latest[row.account_id] = (row.amount_minor, row.snapshot_date)
    return latest


def snapshot_values(repository: Repository) -> list[tuple[date, dict[str, int], int]]:
    """Per snapshot: (date, balances as stored, net worth)."""
    found: dict[date, tuple[dict[str, int], list[int]]] = {}
    for row in repository.entry_rows():
        balances, total = found.setdefault(row.snapshot_date, ({}, [0]))
        balances[row.account_id] = row.amount_minor
        total[0] += row.amount_minor if row.side == AccountSide.ASSET else -row.amount_minor
    return [(day, b, t[0]) for day, (b, t) in sorted(found.items())]
