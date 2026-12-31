"""The net-worth forecast and its stored runs (docs/forecast.md)."""

import statistics
from datetime import date
from decimal import Decimal

from ..data.repository import Repository
from ..engine.cash_projection import (
    Pay,
    add_months,
    card_average,
    find_bonus,
)
from ..engine.forecast import (
    BASELINE,
    OPTIMISTIC,
    PESSIMISTIC,
    AccountState,
    ForecastInputs,
    ForecastResult,
    default_method,
    forecast,
    scenario,
)
from ..engine.forecast_runs import make_run
from ..engine.loan import schedule
from ..models.account import AccountSide
from ..models.money import round_to_minor
from ..models.month import Month, month_text
from .balances import latest_balances
from .cash_flow import employer_pension_minor
from .cash_projection import card_spending_by_month, projection_account
from .investments import equity_summary
from .spending_pace import spending_pace


def _median(values: list[int]) -> int:
    return round(statistics.median(values)) if values else 0


def forecast_inputs(repository: Repository, today: date | None = None) -> ForecastInputs | None:
    """What the forecast starts from: the latest balance sheet, the payslips, the fixed costs,
    the card spending, the SCPI loan and the matching shares still to vest. None without a
    balance sheet."""
    latest = latest_balances(repository)
    if not latest:
        return None
    start = max(day for _, day in latest.values())
    valuations = repository.account_valuations()
    accounts: list[AccountState] = []
    for account in repository.list_accounts(include_archived=False):
        if account.id not in latest:
            continue
        method, rate = valuations.get(
            account.id, (default_method(account.account_type, account.name), None)
        )
        accounts.append(
            AccountState(
                account.id,
                account.name,
                account.side == AccountSide.ASSET,
                method,
                rate,
                latest[account.id][0],
            )
        )
    known = {a.id for a in accounts}

    slips = sorted(repository.payslips(), key=lambda s: s.month)
    recent = slips[-12:]
    pays = [Pay(Month.of(s.month), s.pay_date, s.net_pay_minor, s.tax_minor) for s in recent]
    bonus = find_bonus(pays)
    # The net pay and the contributions taken from it come from the same payslip: a higher
    # contribution to the share plan lowers the net pay by as much. The bonus month is not
    # usual: the medians then.
    salary = pension = shares = 0
    if recent:
        last = recent[-1]
        if bonus is not None and last.month.month == bonus.month_number:
            salary = bonus.usual_minor
            pension = _median([s.pension_minor for s in recent])
            shares = _median([s.equity_minor for s in recent])
        else:
            salary, pension, shares = last.net_pay_minor, last.pension_minor, last.equity_minor
    pension_account = next((a.id for a in accounts if a.method == "pension_2"), None)
    equity_account = repository.equity_account_id()

    pace = spending_pace(repository, today)
    if pace is not None:
        card_minor, card_source = pace.monthly_minor, pace.text
    else:
        running = Month.of(today or date.today())  # the 3 complete months before it
        card_minor = card_average(card_spending_by_month(repository), running)
        card_source = "the last 3 complete months"

    loan_account: str | None = None
    loan_months: dict[str, tuple[int, int, int]] = {}
    for loan in repository.loans():
        quote = repository.fx_rate(loan.currency)
        if quote is None or loan.account_id not in known:
            continue
        loan_account = loan.account_id
        for row in schedule(loan.terms):
            if row.due_date <= start:
                continue
            paid_interest = Decimal(0) if row.deferred else row.interest + row.insurance
            loan_months[month_text(row.due_date)] = (
                round_to_minor(paid_interest * quote[0])[0],
                round_to_minor(row.principal * quote[0])[0],
                round_to_minor(row.closing * quote[0])[0],
            )
        break

    year_before = add_months(start, -12)
    scpi = sum(
        r.chf_minor for r in repository.income_receipts() if year_before < r.receipt_date <= start
    )
    vesting: list[tuple[date, int]] = []
    equity = equity_summary(repository, start)
    for event in equity.calendar:
        if event.vest_date > start and event.net_minor:
            vesting.append((event.vest_date, event.net_minor))

    return ForecastInputs(
        start=start,
        accounts=accounts,
        cash_account_id=projection_account(repository),
        salary_minor=salary,
        bonus=(bonus.month_number, bonus.extra_minor) if bonus else None,
        pension_minor=pension,
        employer_pension_minor=employer_pension_minor(repository),
        pension_account_id=pension_account,
        equity_minor=shares,
        equity_account_id=equity_account if equity_account in known else None,
        fixed_costs=repository.fixed_costs(),
        card_minor=card_minor,
        card_source=card_source,
        loan_account_id=loan_account,
        loan_months=loan_months,
        scpi_monthly_minor=round(scpi / 12),
        vesting=vesting,
        planned=[
            (f.flow_date, f.signed_minor) for f in repository.planned_flows() if f.flow_date > start
        ],
    )


def forecast_scenarios(
    repository: Repository, inputs: ForecastInputs | None = None
) -> list[ForecastResult]:
    """Pessimistic, baseline and optimistic from the stored assumptions, then the saved
    scenarios."""
    inputs = inputs or forecast_inputs(repository)
    if inputs is None:
        return []
    base = repository.forecast_assumptions()
    results = [forecast(inputs, scenario(base, n), n) for n in (PESSIMISTIC, BASELINE, OPTIMISTIC)]
    results += [forecast(inputs, a, name) for _, name, a in repository.saved_scenarios()]
    return results


def record_forecast_run(
    repository: Repository, today: date | None = None, only_existing: bool = False
) -> date | None:
    """Store the baseline forecast from the latest balance sheet (docs/goals.md). Call after
    a change to the balance sheet: only the latest one has its run (re)made, so the runs of
    earlier balance sheets stay as they were made. ``only_existing``: remake the latest
    balance sheet's run if it has one, never start a new one (a single balance edited between
    monthly updates). Returns the date of the run written, else None."""
    inputs = forecast_inputs(repository, today)
    if inputs is None:
        return None
    snapshots = repository.list_snapshots()
    if snapshots and snapshots[-1].snapshot_date > inputs.start:
        return None  # a later balance sheet without entries: nothing to start from
    if only_existing and inputs.start not in {r.snapshot_date for r in repository.forecast_runs()}:
        return None
    base = scenario(repository.forecast_assumptions(), BASELINE)
    repository.save_forecast_run(make_run(inputs, base, today or date.today()))
    return inputs.start
