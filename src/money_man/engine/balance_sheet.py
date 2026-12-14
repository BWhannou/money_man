"""Net worth, history, and grouped balance sheets, calculated from stored entries.

Pure functions over repository rows: no SQL, no UI. All arithmetic is in integer centimes.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from ..data.repository import EntryRow
from ..models.account import AccountSide


@dataclass(frozen=True)
class NetWorthPoint:
    snapshot_date: date
    assets_minor: int
    liabilities_minor: int

    @property
    def net_worth_minor(self) -> int:
        return self.assets_minor - self.liabilities_minor


@dataclass(frozen=True)
class Change:
    since: date
    amount_minor: int


@dataclass(frozen=True)
class BalanceLine:
    account_id: str
    name: str
    amount_minor: int


@dataclass(frozen=True)
class BalanceGroup:
    side: AccountSide
    name: str
    lines: tuple[BalanceLine, ...]

    @property
    def total_minor(self) -> int:
        return sum(line.amount_minor for line in self.lines)


@dataclass(frozen=True)
class BalanceSheet:
    snapshot_date: date
    groups: tuple[BalanceGroup, ...]

    def total_minor(self, side: AccountSide) -> int:
        return sum(group.total_minor for group in self.groups if group.side == side)

    @property
    def net_worth_minor(self) -> int:
        return self.total_minor(AccountSide.ASSET) - self.total_minor(AccountSide.LIABILITY)


def net_worth_history(rows: Iterable[EntryRow]) -> list[NetWorthPoint]:
    assets: dict[date, int] = {}
    liabilities: dict[date, int] = {}
    for row in rows:
        assets.setdefault(row.snapshot_date, 0)
        liabilities.setdefault(row.snapshot_date, 0)
        if row.side == AccountSide.ASSET:
            assets[row.snapshot_date] += row.amount_minor
        else:
            liabilities[row.snapshot_date] += row.amount_minor
    return [NetWorthPoint(day, assets[day], liabilities[day]) for day in sorted(assets)]


def change_since_previous(history: Sequence[NetWorthPoint]) -> Change | None:
    """Change of net worth since the snapshot before the latest one."""
    if len(history) < 2:
        return None
    latest, previous = history[-1], history[-2]
    return Change(previous.snapshot_date, latest.net_worth_minor - previous.net_worth_minor)


def change_over(history: Sequence[NetWorthPoint], days: int) -> Change | None:
    """Change of net worth since the last snapshot at least ``days`` before the latest."""
    if not history:
        return None
    latest = history[-1]
    cutoff = latest.snapshot_date - timedelta(days=days)
    earlier = [point for point in history if point.snapshot_date <= cutoff]
    if not earlier:
        return None
    start = earlier[-1]
    return Change(start.snapshot_date, latest.net_worth_minor - start.net_worth_minor)


def balance_sheet(
    rows: Iterable[EntryRow], snapshot_date: date | None = None
) -> BalanceSheet | None:
    """Grouped balance sheet for one snapshot (the latest by default).

    Accounts with a zero balance are left out; groups keep the order of their first account.
    """
    rows = list(rows)
    if not rows:
        return None
    day = snapshot_date or max(row.snapshot_date for row in rows)
    selected = sorted(
        (row for row in rows if row.snapshot_date == day and row.amount_minor != 0),
        key=lambda row: (row.side != AccountSide.ASSET, row.sort_order, row.account_name),
    )
    groups: dict[tuple[AccountSide, str], list[BalanceLine]] = {}
    for row in selected:
        groups.setdefault((row.side, row.group_name or "Other"), []).append(
            BalanceLine(row.account_id, row.account_name, row.amount_minor)
        )
    return BalanceSheet(
        snapshot_date=day,
        groups=tuple(
            BalanceGroup(side, name, tuple(lines)) for (side, name), lines in groups.items()
        ),
    )
