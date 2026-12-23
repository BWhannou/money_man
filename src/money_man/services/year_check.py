"""The yearly check of the year-on-year split (engine/year_on_year.check_year): the
investment accounts' imported flows, and for the other accounts what the app records of the
money put in."""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

from ..data.flow_store import AccountFlow, FlowPeriod
from ..data.repository import EntryRow, Repository
from ..engine.fixed_costs import SAVING
from ..engine.loan import schedule
from ..engine.year_on_year import AccountYear, YearCheck, check_year
from ..models.account import AccountSide
from ..models.money import round_to_minor
from ..models.month import Month
from .cash_flow import employer_pension_minor, pension_account_id, vested_shares

Recorded = dict[str, list[tuple[date, int, str]]]
LOSS_KEY = "year_check.loss_accounts"  # JSON list of account ids
FORMER_KEY = "year_check.former_owners"  # JSON list of ``FormerOwner``


@dataclass(frozen=True)
class FormerOwner:
    """A bank portfolio whose balance was under another account of the balance sheet up to
    a day: its transactions until then are that account's. ``value_minor``: what moved from
    that account to the portfolio's own the day after; 0 when the portfolio was emptied.
    ``since``: when its list is known to miss nothing from an earlier day than it starts."""

    portfolio_id: str  # the account its transaction list is imported into
    account_id: str  # the account its balance was under
    until: date
    value_minor: int = 0
    since: date | None = None


def former_owners(repository: Repository) -> list[FormerOwner]:
    stored = repository.get_setting(FORMER_KEY)
    return [
        FormerOwner(
            o["portfolio"],
            o["account"],
            date.fromisoformat(o["until"]),
            o["value"],
            date.fromisoformat(o["since"]) if o["since"] else None,
        )
        for o in (json.loads(stored) if stored else [])
    ]


def save_former_owners(repository: Repository, owners: Sequence[FormerOwner]) -> None:
    found = [
        {
            "portfolio": o.portfolio_id,
            "account": o.account_id,
            "until": o.until.isoformat(),
            "value": o.value_minor,
            "since": o.since.isoformat() if o.since else None,
        }
        for o in owners
    ]
    repository.set_setting(FORMER_KEY, json.dumps(found) if found else None)


def owned_flows(repository: Repository) -> tuple[list[AccountFlow], list[FlowPeriod]]:
    """The imported flows and their periods, by the account the balance sheets had them
    under (``FormerOwner``). A former owner's flows count on their trade date, as its
    balances did, and its own list continues the portfolio's."""
    flows, periods = repository.account_flows(), repository.flow_periods()
    owners = former_owners(repository)
    until = {o.portfolio_id: o for o in owners}
    found = []
    for f in flows:
        o, traded = until.get(f.account_id), f.trade_date or f.flow_date
        if o is not None and traded <= o.until:
            f = replace(f, account_id=o.account_id, flow_date=traded)
        found.append(f)
    extended = list(periods)
    for o in owners:
        if o.value_minor:
            day = o.until + timedelta(days=1)
            found.append(AccountFlow(o.account_id, day, "money out", -o.value_minor))
            found.append(AccountFlow(o.portfolio_id, day, "money in", o.value_minor))
        starts = [p.start for p in periods if p.account_id == o.portfolio_id]
        ends = [p.end for p in periods if p.account_id == o.account_id]
        if starts:
            start = min(starts) if o.since is None else min(o.since, *starts)
            extended.append(FlowPeriod(o.account_id, start, max([*ends, o.until])))
    return found, extended


def loss_accounts(repository: Repository) -> set[str]:
    """The accounts whose change counts as a loss, not market (a loan not repaid)."""
    stored = repository.get_setting(LOSS_KEY)
    return set(json.loads(stored)) if stored else set()


def set_loss_account(repository: Repository, account_id: str, loss: bool) -> None:
    accounts = loss_accounts(repository)
    if loss:
        accounts.add(account_id)
    else:
        accounts.discard(account_id)
    repository.set_setting(LOSS_KEY, json.dumps(sorted(accounts)) if accounts else None)


def recorded_money_in(repository: Repository, start: date, end: date) -> Recorded:
    """Per account, the money put in (+) or taken out (-) the app records, by day: transfers
    and trades paid from outside, standing orders into it, the payslips' pension (with the
    employer's part) and equity plan contributions, vested shares less sales, and a loan's
    principal repaid (in CHF at today's rate)."""
    found: Recorded = {}

    def add(account_id: str | None, day: date, amount: int, source: str) -> None:
        if account_id and amount:
            found.setdefault(account_id, []).append((day, amount, source))

    for t in repository.list_transfers():
        add(t.to_account_id, t.transfer_date, t.amount_minor, "transfers")
        add(t.from_account_id, t.transfer_date, -t.amount_minor, "transfers")
    for account_id, day, cash in repository.outside_trades():
        add(account_id, day, cash, "trades")
    months = list(Month.of(start).until(Month.of(end)))
    for cost in repository.fixed_costs():
        if cost.kind != SAVING or cost.target_account_id is None:
            continue
        for month in months:
            if cost.due(month):
                add(
                    cost.target_account_id,
                    cost.pay_date(month),
                    cost.amount_minor,
                    "standing orders",
                )
    pension, equity = pension_account_id(repository), repository.equity_account_id()
    employer = employer_pension_minor(repository)
    for slip in repository.payslips():
        day = slip.pay_date or Month.of(slip.month).last_day
        add(pension, day, slip.pension_minor, "payslips")
        add(pension, day, employer, "employer")
        add(equity, day, slip.equity_minor, "payslips")
    for day, value in vested_shares(repository):
        add(equity, day, value, "vested shares")
    for sale in repository.equity_sales():
        add(equity, sale.sale_date, -sale.net_minor, "sales")
    for loan in repository.loans():
        quote = repository.fx_rate(loan.currency)
        rate = quote[0] if quote is not None else (Decimal(1) if loan.currency == "CHF" else None)
        if rate is None:
            continue
        for row in schedule(loan.terms):
            if not row.deferred and row.principal:
                add(
                    loan.account_id,
                    row.due_date,
                    round_to_minor(row.principal * rate)[0],
                    "loan schedule",
                )
    return found


def year_check(
    repository: Repository, rows: Sequence[EntryRow]
) -> Callable[[date, date], YearCheck]:
    """For a window (start, end): each account's market part, or unchecked."""
    flows: dict[str, list[tuple[date, int]]] = {}
    listed, covered = owned_flows(repository)
    for f in listed:
        if f.flow_minor:
            flows.setdefault(f.account_id, []).append((f.flow_date, f.flow_minor))
    trades: dict[str, list[tuple[date, int]]] = {}
    for t in repository.list_trades():
        trades.setdefault(t.account_id, []).append((t.trade_date, t.cash_minor))
    periods: dict[str, list[tuple[date, date]]] = {}
    for p in covered:
        periods.setdefault(p.account_id, []).append((p.start, p.end))
    values: dict[str, dict[date, int]] = {}
    about: dict[str, tuple[str, str]] = {}
    for r in rows:
        sign = -1 if r.side == AccountSide.LIABILITY else 1
        values.setdefault(r.account_id, {})[r.snapshot_date] = sign * r.amount_minor
        about[r.account_id] = (r.account_name, r.account_type)
    if not values:
        return lambda start, end: YearCheck()
    days = sorted({d for v in values.values() for d in v})
    recorded = recorded_money_in(repository, days[0], days[-1])
    losses = loss_accounts(repository)
    accounts = [
        AccountYear(
            account_id,
            about[account_id][0],
            about[account_id][1],
            values[account_id],
            flows.get(account_id, ()),
            periods.get(account_id, ()),
            recorded.get(account_id, ()),
            account_id in losses,
            trades.get(account_id, ()),
        )
        for account_id in values
    ]
    return lambda start, end: check_year(accounts, start, end)
