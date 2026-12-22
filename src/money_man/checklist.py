"""The monthly routine as a checklist (docs/monthly_routine.md): each step's status for one
month, found from the data where the app can see it, else ticked by hand.

Statuses:
- ``done``: the app sees it done, or it was ticked;
- ``todo``: to do now;
- ``waiting``: not due yet (the payslip before payday, a transfer planned later in the month);
- ``check``: the app cannot see it; tick it when done;
- ``suggested``: advice, not a task (the cash step: top up, or move the surplus): it never
  counts as left to do, and the month can be done without it.

Ticks are kept per month in the setting ``checklist.YYYY-MM`` (a JSON list of step keys).
A tick also marks a step the app sees as not done (e.g. no SCPI distribution this quarter).
"""

import json
from dataclasses import dataclass, replace
from datetime import date, timedelta

from .data.repository import CARRIED, Repository
from .engine.goals import MONTHLY_METRICS
from .goal_board import invest_hint
from .models.month import Month
from .services.cash_projection import cash_projection, projection_account
from .services.projects import payments_to_confirm
from .services.trips import balance_sheet_day, through_accounts
from .services.trips import covered as covers
from .ui.overview_model import format_chf

DONE, TODO, WAITING, CHECK, SUGGESTED = "done", "todo", "waiting", "check", "suggested"
PRICE_GRACE_DAYS = 4  # a close up to 4 days before the month counts (weekend, holidays)
EQUITY_FORMAT = "ubs_equity_plan"


@dataclass(frozen=True)
class Step:
    key: str
    title: str
    status: str
    detail: str
    screen: str | None  # the screen where it is done (a page label)
    ticked: bool = False
    tab: str | None = None  # the Finance screen's tab


def ticks_key(month: Month) -> str:
    return f"checklist.{month}"


def ticks(repository: Repository, month: Month) -> set[str]:
    stored = repository.get_setting(ticks_key(month))
    return set(json.loads(stored)) if stored else set()


def set_tick(repository: Repository, month: Month, key: str, ticked: bool) -> None:
    keys = ticks(repository, month)
    keys = keys | {key} if ticked else keys - {key}
    repository.set_setting(ticks_key(month), json.dumps(sorted(keys)) if keys else None)


def _names(names: list[str], limit: int = 3) -> str:
    shown = ", ".join(names[:limit])
    return shown + (f" and {len(names) - limit} more" if len(names) > limit else "")


# --- The steps ---------------------------------------------------------------------------------


def _equity(repository: Repository, month: Month) -> Step | None:
    days = repository.import_days(EQUITY_FORMAT)
    if not days and repository.equity_account_id() is None:
        return None
    title = "UBS shares: import the portal export"
    done = [d for d in days if d in month]
    if done:
        return Step("equity", title, DONE, f"Imported on {done[0]}.", "Equity plan")
    last = f"Last import {days[0]}." if days else "Never imported."
    return Step(
        "equity",
        title,
        TODO,
        f"{last} Download PortfolioDetails.csv from the portal; the import also sets the "
        "UBS shares balance.",
        "Equity plan",
    )


def _prices(repository: Repository, month: Month) -> Step | None:
    quoted = [i for i in repository.price_instruments() if i.quote_symbol]
    if not quoted:
        return None
    title = "Fetch the prices (Yahoo)"
    since = month.first_day - timedelta(days=PRICE_GRACE_DAYS)
    stale = [i for i in quoted if i.previous_date is None or i.previous_date < since]
    if not stale:
        oldest = min(i.previous_date for i in quoted if i.previous_date)
        return Step(
            "prices", title, DONE, f"{len(quoted)} prices, the oldest of {oldest}.", "Investments"
        )
    return Step(
        "prices",
        title,
        TODO,
        f"{len(stale)} of {len(quoted)} not fetched this month: {_names([i.name for i in stale])}.",
        "Investments",
    )


def _ubs_export(repository: Repository, month: Month) -> Step | None:
    """December: each account kept from a UBS positions export gets this year's export,
    which sets the units the purchases by rule only estimate."""
    if month.number != 12:
        return None
    dates = repository.ubs_export_dates()
    if not dates:
        return None
    title = "Import the UBS positions export (yearly)"
    names = {a.id: a.name for a in repository.list_accounts()}
    stale = [names.get(a, a) for a, day in dates.items() if day.year < month.year]
    if stale:
        return Step(
            "ubs_export",
            title,
            TODO,
            f"No export this year for {_names(stale)}: export each portfolio's positions "
            "(CSV) from UBS e-banking and import them.",
            "Investments",
        )
    return Step(
        "ubs_export", title, DONE, f"{len(dates)} account(s) checked this year.", "Investments"
    )


def _pillar3a(repository: Repository, month: Month) -> Step | None:
    """December: the 3a accounts' transaction lists (PDF), which check the units the app
    estimated month by month from the standing order (docs/pillar3a.md)."""
    if month.number != 12:
        return None
    accounts = repository.sub_account_ids()
    if not accounts:
        return None
    title = "Check the pillar 3a with its transaction lists (yearly)"
    names = {a.id: a.name for a in repository.list_accounts()}
    stale = []
    for account_id in accounts:
        checked_on, _, _ = repository.sub_account_state(account_id)
        if checked_on is None or checked_on.year < month.year:
            stale.append(names.get(account_id, account_id))
    if stale:
        return Step(
            "pillar3a",
            title,
            TODO,
            f"Not checked this year: {_names(stale)}. In UBS e-banking, save each 3a "
            'account\'s transaction list as PDF, then Investments, "Check the 3a (PDF)" '
            "(Net Worth Data/Investments/pillar 3a).",
            "Investments",
        )
    return Step(
        "pillar3a", title, DONE, f"{len(accounts)} account(s) checked this year.", "Investments"
    )


def _ubs_transactions(repository: Repository, month: Month) -> Step | None:
    """December: each UBS portfolio's transaction list of the year (from 01.12 of last
    year), which checks the year-on-year split on the Overview."""
    if month.number != 12:
        return None
    candidates = (
        set(repository.ubs_export_dates()) | {p.account_id for p in repository.flow_periods()}
    ) - set(repository.sub_account_ids())  # the 3a has its own step
    if not candidates:
        return None
    title = "Import the UBS transaction lists (yearly)"
    names = {a.id: a.name for a in repository.list_accounts()}
    # An archived account's list was imported for its past only.
    candidates &= {a.id for a in repository.list_accounts(include_archived=False)}
    done = candidates & {p.account_id for p in repository.flow_periods() if p.end in month}
    missing = sorted(names.get(a, a) for a in candidates - done)
    if missing:
        return Step(
            "ubs_transactions",
            title,
            TODO,
            f"No transaction list this year for {_names(missing)}: export each portfolio's "
            f"transactions from 01.12.{month.year - 1} (CSV) and import them.",
            "Investments",
        )
    return Step(
        "ubs_transactions",
        title,
        DONE,
        f"{len(done)} account(s): the year-on-year split is checked.",
        "Investments",
    )


def _real_estate(repository: Repository) -> Step | None:
    holdings = repository.real_estate_holdings()
    if not holdings:
        return None
    dates = [f"{h.name}: value of {h.value_date or 'no date'}" for h in holdings]
    return Step(
        "real_estate",
        "Real estate: check the SCPI withdrawal value",
        CHECK,
        "; ".join(dates) + ". Update it under Edit holding if it changed.",
        "Real estate",
    )


def _balances(repository: Repository, month: Month) -> Step:
    title = "Monthly update of the balance sheet"
    rows = [r for r in repository.entry_rows() if r.snapshot_date in month]
    if not rows:
        return Step(
            "balances",
            title,
            TODO,
            "No balance sheet this month yet. Balance sheet, Monthly update.",
            "Balance sheet",
        )
    day = max(r.snapshot_date for r in rows)
    active = {a.id for a in repository.list_accounts() if a.active}
    # A value carried from an earlier balance sheet of the same month was updated this month.
    updated = {r.account_id for r in rows if r.source != CARRIED}
    carried = [
        r.account_name
        for r in rows
        if r.snapshot_date == day
        and r.source == CARRIED
        and r.account_id in active
        and r.account_id not in updated
    ]
    if carried:
        return Step(
            "balances",
            title,
            TODO,
            f"Balance sheet of {day}: {len(carried)} not updated ({_names(carried)}).",
            "Balance sheet",
        )
    return Step("balances", title, DONE, f"Balance sheet of {day}, every account updated.", None)


def _transfers(repository: Repository, month: Month) -> Step:
    count = sum(1 for t in repository.list_transfers() if t.transfer_date in month)
    return Step(
        "transfers",
        "Record other money moved between your own accounts",
        CHECK,
        f"{count} transfer(s) recorded this month. Unrecorded, the Flows screen counts the "
        "money as saved or spent.",
        "Transfers",
    )


def _payslip(repository: Repository, month: Month, today: date) -> Step | None:
    slips = repository.payslips()
    if not slips:
        return None
    title = "Import the payslip"
    if any(s.month in month for s in slips):
        return Step("payslip", title, DONE, f"Payslip of {month} imported.", "Cash flow")
    pay_days = [s.pay_date.day for s in slips if s.pay_date]
    expected = month.day(pay_days[-1]) if pay_days else None
    if expected is not None and today < expected:
        return Step("payslip", title, WAITING, f"Expected around {expected}.", "Cash flow")
    return Step("payslip", title, TODO, f"No payslip for {month} yet.", "Cash flow")


def _scpi(repository: Repository, month: Month) -> Step | None:
    receipts = sorted(repository.income_receipts(), key=lambda r: r.receipt_date)
    if not receipts:
        return None
    title = "SCPI distribution (quarterly)"
    here = [r for r in receipts if r.receipt_date in month]
    if here:
        return Step("scpi", title, DONE, f"Received on {here[-1].receipt_date}.", "Cash flow")
    before = [r.receipt_date for r in receipts if r.receipt_date < month.first_day]
    if not before:
        return None
    last = before[-1]
    expected = Month.of(last) + 3
    if expected <= month:
        return Step(
            "scpi",
            title,
            TODO,
            f"Last one on {last}; the next is due in {expected}. Add it when it arrives "
            "(Cash flow, Add SCPI income), or tick it if none came.",
            "Cash flow",
        )
    return Step("scpi", title, WAITING, f"Last one on {last}; next expected in {expected}.", None)


def _card(repository: Repository, month: Month) -> Step | None:
    cards = {a.id: a.name for a in repository.list_accounts() if a.account_type == "credit_card"}
    coverage = {k: v for k, v in repository.statement_coverage().items() if k in cards}
    if not coverage:
        return None
    title = "Import the card statement"
    needed = month.first_day - timedelta(days=1)  # the previous month complete
    late = {cards[k]: max(end for _, end in v) for k, v in coverage.items()}
    missing = {name: end for name, end in late.items() if end < needed}
    covered = "; ".join(f"{name} to {end}" for name, end in sorted(late.items()))
    # The card paying into Revolut also has to reach the balance sheet, for the trips.
    sheet = balance_sheet_day(repository, month) if repository.ubs_account_periods() else None
    paying = {cards[k] for k in repository.top_up_cards() & {*coverage}}
    short = sorted(name for name in paying if sheet and late[name] < sheet)
    if short and not missing:
        return Step(
            "card",
            title,
            TODO,
            f"Covered: {covered}. The trips need {_names(short)} up to the balance sheet of "
            f"{sheet}.",
            "Transactions",
        )
    if not missing:
        return Step("card", title, DONE, f"Covered: {covered}.", "Transactions")
    return Step(
        "card",
        title,
        TODO,
        f"Covered: {covered}. Import up to {needed} at least, then check the categories.",
        "Transactions",
    )


def _account(repository: Repository, month: Month) -> Step | None:
    """The UBS cash account statement: its Wise and Revolut rows, for the trips."""
    periods = repository.ubs_account_periods()
    if not periods or not through_accounts(repository):
        return None
    title = "Import the UBS cash account statement"
    end = max(last for _, last in periods)
    day = balance_sheet_day(repository, month)
    if day is None:
        detail = f"Covered to {end}. Download it a few days after this month's balance sheet."
        return Step("account", title, WAITING, detail, "Transactions")
    if covers(periods, month.first_day, day):
        return Step("account", title, DONE, f"Covered to {end}.", "Transactions")
    return Step(
        "account",
        title,
        TODO,
        f"Covered to {end}. The trips need it up to the balance sheet of {day}.",
        "Transactions",
    )


def _fixed_costs(repository: Repository, month: Month) -> Step:
    due = [c for c in repository.fixed_costs() if c.due(month)]
    return Step(
        "fixed_costs",
        "Fixed costs: only if one changed",
        CHECK,
        f"{len(due)} due this month, {format_chf(sum(c.amount_minor for c in due))}. Add, "
        "change or end one under Fixed costs; tick when checked.",
        "Cash flow",
    )


def _cash(repository: Repository, month: Month, today: date) -> Step | None:
    step = _cash_step(repository, month, today)
    if step is None or month != Month.of(today):
        return step
    hint = invest_hint(repository, today)
    if not hint:
        return step
    return Step(step.key, step.title, step.status, f"{step.detail} Goals: {hint}.", step.screen)


def _cash_step(repository: Repository, month: Month, today: date) -> Step | None:
    account_id = projection_account(repository)
    projection = cash_projection(repository, account_id, today) if account_id else None
    if projection is None:
        return None
    title = "Cash: move the surplus to investments, or top up"
    buys = [t for t in repository.list_trades() if t.trade_date in month]
    bought = sum(t.cash_minor for t in buys if t.cash_minor > 0)
    free = projection.free_to_move_minor
    stale = ""
    if not any(
        r.account_id == account_id and r.source != CARRIED and r.snapshot_date in month
        for r in repository.entry_rows()
    ):
        stale = " Update this account's balance first: the projection starts from it."
    if free < 0:
        below = projection.first_below_reserve
        when = " now" if below is None or below[0] <= today else f" before {below[0]}"
        return Step(
            "cash",
            title,
            SUGGESTED,
            f"Top up {format_chf(-free)}{when}: the account falls below its reserve.{stale}",
            "Cash projection",
        )
    if bought:
        return Step(
            "cash",
            title,
            DONE,
            f"{format_chf(bought)} invested this month ({len(buys)} trade(s)).",
            "Investments",
        )
    end = month.last_day
    planned = [t for t in projection.transfers if t.day <= end]
    if not planned:
        later = projection.transfers[:1]
        detail = "Nothing to move this month: the account stays below its ceiling."
        if later:
            detail += f" Next: {format_chf(-later[0].amount_minor)} on {later[0].day}."
        return Step("cash", title, DONE, detail, "Cash projection")
    first = planned[0]
    status = WAITING if first.day > today else SUGGESTED
    return Step(
        "cash",
        title,
        status,
        f"Move {format_chf(-first.amount_minor)} to investments on {first.day}, then record "
        f"the buy on Investments.{stale}",
        "Cash projection",
    )


def _projects(repository: Repository, today: date) -> Step | None:
    """The decided projects' payments whose date has passed; no step without one."""
    late = payments_to_confirm(repository, today)
    if not late:
        return None
    names = _names(sorted({project.name for project, _ in late}))
    return Step(
        "projects",
        "Projects: confirm the payments",
        TODO,
        f"{len(late)} payment(s) with a past date not ticked ({names}). Tick them, or change "
        "their amount or date.",
        "Finance",
        tab="Projects",
    )


def _plan_next_year(repository: Repository, month: Month) -> Step | None:
    """December: next year's goals entered and planned before 1 January."""
    if month.number != 12:
        return None
    year = month.year + 1
    title = f"Plan {year}: enter next year's goals and make the plan"
    goals = [g for g in repository.goals() if g.year == year]
    if not goals:
        return Step(
            "plan_next",
            title,
            TODO,
            f"No goal for {year} yet: add them on Goals, then "
            "make the plan after this month's balance sheet.",
            "Goals",
        )
    planned = repository.goal_plans(year)
    waiting = [g.name for g in goals if g.id not in planned and g.metric not in MONTHLY_METRICS]
    if waiting:
        return Step(
            "plan_next",
            title,
            TODO,
            f"{len(goals)} goal(s) for {year}; not planned yet: {_names(waiting)}.",
            "Goals",
        )
    return Step("plan_next", title, DONE, f"{len(goals)} goal(s) for {year}, planned.", "Goals")


def progress(steps: list[Step]) -> tuple[int, int, int]:
    """(done, tasks, left now): a suggestion is not a task, so it never holds the month."""
    tasks = [s for s in steps if s.status != SUGGESTED]
    done = sum(1 for s in tasks if s.status == DONE)
    return done, len(tasks), sum(1 for s in tasks if s.status in (TODO, CHECK))


def month_checklist(repository: Repository, month: Month, today: date | None = None) -> list[Step]:
    """The routine's steps for ``month``, in the order of docs/monthly_routine.md.
    Steps that do not apply (no SCPI, no card statement ever imported) are left out."""
    day = today or date.today()
    steps = [
        _equity(repository, month),
        _prices(repository, month),
        _ubs_export(repository, month),
        _ubs_transactions(repository, month),
        _pillar3a(repository, month),
        _real_estate(repository),
        _balances(repository, month),
        _transfers(repository, month),
        _payslip(repository, month, day),
        _scpi(repository, month),
        _card(repository, month),
        _account(repository, month),
        _fixed_costs(repository, month),
        Step(
            "review",
            "Check the cash flow statement and the Overview",
            CHECK,
            "Anything surprising: a category far above usual, a saving rate off, an account "
            "that did not move.",
            "Cash flow",
        ),
        _projects(repository, day),
        _cash(repository, month, day),
        Step(
            "goals",
            "Look at the goals",
            CHECK,
            "Where each goal stands against its plan, and what this month needs. Once a year: "
            "review the forecast's assumptions.",
            "Goals",
        ),
        _plan_next_year(repository, month),
    ]
    ticked = ticks(repository, month)
    found = []
    for step in steps:
        if step is None:
            continue
        if step.key in ticked:
            step = replace(step, status=DONE, ticked=True)
        found.append(step)
    return found
