"""The yearly check of the year-on-year split (engine/year_on_year.check_year): the
investment accounts' imported flows, and for the other accounts what the app records of the
money put in."""

import json
from collections.abc import Callable, Sequence
from datetime import date
from decimal import Decimal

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
    for f in repository.account_flows():
        if f.flow_minor:
            flows.setdefault(f.account_id, []).append((f.flow_date, f.flow_minor))
    trades: dict[str, list[tuple[date, int]]] = {}
    for t in repository.list_trades():
        trades.setdefault(t.account_id, []).append((t.trade_date, t.cash_minor))
    periods: dict[str, list[tuple[date, date]]] = {}
    for p in repository.flow_periods():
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
