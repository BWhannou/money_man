"""The yearly check of the year-on-year split: the accounts' imported flows
(engine/year_on_year.check_year)."""

from collections.abc import Callable, Sequence
from datetime import date

from ..data.repository import EntryRow, Repository
from ..engine.year_on_year import AccountYear, YearCheck, check_year
from ..models.account import AccountSide


def year_check(
    repository: Repository, rows: Sequence[EntryRow]
) -> Callable[[date, date], YearCheck]:
    """For a window (start, end): each account's market part from its flows, or unchecked."""
    flows: dict[str, list[tuple[date, int]]] = {}
    for f in repository.account_flows():
        if f.flow_minor:
            flows.setdefault(f.account_id, []).append((f.flow_date, f.flow_minor))
    periods: dict[str, list[tuple[date, date]]] = {}
    for p in repository.flow_periods():
        periods.setdefault(p.account_id, []).append((p.start, p.end))
    values: dict[str, dict[date, int]] = {}
    about: dict[str, tuple[str, str]] = {}
    for r in rows:
        sign = -1 if r.side == AccountSide.LIABILITY else 1
        values.setdefault(r.account_id, {})[r.snapshot_date] = sign * r.amount_minor
        about[r.account_id] = (r.account_name, r.account_type)
    accounts = [
        AccountYear(
            account_id,
            about[account_id][0],
            about[account_id][1],
            values[account_id],
            flows.get(account_id, ()),
            periods.get(account_id, ()),
        )
        for account_id in values
    ]
    return lambda start, end: check_year(accounts, start, end)
