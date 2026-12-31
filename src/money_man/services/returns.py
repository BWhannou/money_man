"""The returns and costs of a year, account by account (docs/finance.md). The money put in
and taken out comes from the yearly check (services/year_check.py), so a return here and the
Overview's market part always agree."""

import json
from dataclasses import dataclass
from datetime import date

from ..data.repository import EntryRow, Repository
from ..engine.loan import schedule
from ..engine.returns import (
    DailyIndex,
    money_weighted_return,
    pension_base,
    pension_interest,
)
from ..engine.year_on_year import NOTHING_RECORDED, AccountCheck
from ..models.account import AccountSide
from ..models.money import round_to_minor
from .cash_flow import pension_account_id
from .employer_risk import ETF_SERIES, FX_SERIES
from .investments import account_portfolios
from .real_estate import DISTRIBUTION
from .year_check import owned_flows, year_check

RATES_KEY = "returns.pension_rates"  # JSON {year: rate}, typed by the user
INDEX_BAND = 0.01  # within a point of the index: neither ahead nor behind
CASH_PREFIX = "CASH-"  # the position holding an account's own cash


@dataclass(frozen=True)
class AccountReturn:
    account_id: str
    name: str
    group: str
    result_minor: int | None  # gained (+) or lost (-); None: not known
    rate: float | None
    average_minor: int  # average of the year's balance sheets
    fee_rate: float | None = None  # the funds' expense ratio, weighted
    fees_minor: int | None = None  # fund fees of the year, already in the return
    trade_fees_minor: int = 0  # recorded sale fees, already in the return
    why: str = ""  # why it is not known, or how it is estimated
    compared: bool = True  # next to the index
    invested: bool = False  # an investment account, not shares, property or a pension
    index_rate: float | None = None  # the same money in the world index, on the same days
    in_funds: bool = False  # in funds the user chooses: fair to judge against the index

    @property
    def against_index(self) -> int | None:
        """1 ahead of the same money in the index, -1 behind, 0 within ``INDEX_BAND``, to the
        0.1 % shown; None when it is not known or not a fair comparison."""
        if self.rate is None or self.index_rate is None or not self.in_funds:
            return None
        gap = round(round(self.rate, 3) - round(self.index_rate, 3), 3)
        return 0 if abs(gap) <= INDEX_BAND else 1 if gap > 0 else -1


@dataclass(frozen=True)
class Together:
    """Several accounts as one: their money counted from the day it came in or went out."""

    accounts: int
    result_minor: int
    rate: float | None
    index_rate: float | None  # the same money in the world index


@dataclass(frozen=True)
class _Year:
    """One account's year, to add up with the others."""

    first_minor: int
    last_minor: int
    flows: list[tuple[date, int]]
    result_minor: int
    in_funds: bool


def _together(years: list[_Year], start: date, end: date, world: DailyIndex) -> Together | None:
    if not years:
        return None
    first, last = sum(y.first_minor for y in years), sum(y.last_minor for y in years)
    flows = [f for y in years for f in y.flows]
    return Together(
        len(years),
        sum(y.result_minor for y in years),
        money_weighted_return(start, end, first, last, flows),
        world.same_money(start, end, first, flows),
    )


@dataclass(frozen=True)
class LoanHurdle:
    """What a property bought with a loan must earn to pay for the loan. Not the loan's rate:
    that one is counted on what is owed, which can be more than the property is worth."""

    name: str  # the property
    cost_minor: int  # the interest and insurance of the period, at the latest exchange rate
    needed: float  # the return that earns exactly this
    loan_rate: float


@dataclass(frozen=True)
class ReturnsView:
    year: int
    start: date
    end: date
    accounts: tuple[AccountReturn, ...]
    index: float | None  # MSCI World, dividends reinvested, in CHF, over the same days
    loan_rates: tuple[tuple[str, float], ...]
    overall: Together | None = None  # every account whose return is known, but the pension fund
    funds: Together | None = None  # of them, the accounts in funds the user chooses
    not_known: int = 0  # accounts left out of ``overall``, the pension fund not counted
    hurdle: LoanHurdle | None = None

    @property
    def fund_fees_minor(self) -> int:
        return sum(a.fees_minor or 0 for a in self.accounts)

    @property
    def trade_fees_minor(self) -> int:
        return sum(a.trade_fees_minor for a in self.accounts)


def _windows(days: list[date]) -> dict[int, tuple[date, date]]:
    """Per year: from the last balance sheet of the December before to the year's last."""
    found = {}
    for year in sorted({d.year for d in days}):
        before = [d for d in days if (d.year, d.month) == (year - 1, 12)]
        inside = [d for d in days if d.year == year]
        if before:
            found[year] = (max(before), max(inside))
    return found


def return_years(repository: Repository) -> list[int]:
    return list(_windows([s.snapshot_date for s in repository.list_snapshots()]))


def pension_rates(repository: Repository) -> dict[int, float]:
    stored = repository.get_setting(RATES_KEY)
    return {int(y): float(rate) for y, rate in json.loads(stored).items()} if stored else {}


def save_pension_rate(repository: Repository, year: int, rate: float | None) -> None:
    """The interest rate the pension fund credited for the year; None: back to the estimate."""
    rates = pension_rates(repository)
    if rate is None:
        rates.pop(year, None)
    else:
        rates[year] = rate
    text = json.dumps({str(y): rates[y] for y in sorted(rates)}) if rates else None
    repository.set_setting(RATES_KEY, text)


def _pension(
    repository: Repository, about: EntryRow, values: dict[date, int], year: int, average: int
) -> AccountReturn:
    typed = pension_rates(repository).get(year)
    base = pension_base(values, year)
    result, rate, why = None, None, "known in January"
    estimate = pension_interest(values, year)
    if typed is not None:
        result, rate = (round(base * typed) if base else None), typed
        why = "interest rate typed"
    elif estimate is not None:
        result, rate, why = estimate.interest_minor, estimate.rate, "estimated interest"
    elif max(values) >= date(year + 1, 2, 1):
        why = "type the interest rate"
    return AccountReturn(
        about.account_id,
        about.account_name,
        about.group_name,
        result,
        rate,
        average,
        why=why,
        compared=False,
    )


def world_index(repository: Repository) -> DailyIndex:
    """MSCI World with dividends, in CHF, from the history fetched for the employer risk."""
    info = repository.market_history_info()
    if ETF_SERIES not in info or FX_SERIES not in info:
        return DailyIndex(())
    return DailyIndex.of(
        repository.market_history(ETF_SERIES),
        repository.market_history(FX_SERIES),
        min(date.fromisoformat(info[s][2]) for s in (ETF_SERIES, FX_SERIES)),
    )


def _hurdle(
    repository: Repository, years: dict[str, _Year], names: dict[str, str], start: date, end: date
) -> LoanHurdle | None:
    """For the first property bought with a loan."""
    loans = {loan.account_id: loan for loan in repository.loans()}
    for holding in repository.real_estate_holdings():
        loan = loans.get(holding.loan_account_id or "")
        found = years.get(holding.account_id)
        quote = repository.fx_rate(loan.currency) if loan else None
        if loan is None or found is None or quote is None:
            continue
        cost = sum(
            round_to_minor((row.interest + row.insurance) * quote[0])[0]
            for row in schedule(loan.terms)
            if start < row.due_date <= end and not row.deferred
        )
        # The return if the result had been the loan's cost, with the same flows.
        last = found.last_minor + cost - found.result_minor
        needed = money_weighted_return(start, end, found.first_minor, last, found.flows)
        if cost and needed is not None:
            name = names.get(holding.account_id, "Property")
            return LoanHurdle(name, cost, needed, float(loan.terms.annual_rate))
    return None


def returns_view(repository: Repository, year: int) -> ReturnsView | None:
    rows = repository.entry_rows()
    window = _windows(sorted({r.snapshot_date for r in rows})).get(year)
    if window is None:
        return None
    start, end = window
    check = year_check(repository, rows)(start, end)
    checks: dict[str, AccountCheck] = {a.account_id: a for a in check.accounts}
    pension = pension_account_id(repository)
    holdings = {h.account_id for h in repository.real_estate_holdings()}
    portfolios = {p.account_id: p for p in account_portfolios(repository)}
    paid_out: dict[str, list[tuple[date, int]]] = {}
    for f in owned_flows(repository)[0]:
        portfolio = portfolios.get(f.account_id)
        # A balance without a cash line cannot hold its dividends: they were paid out.
        if (
            f.kind == "distribution"
            and portfolio is not None
            and not any(p.instrument_id.startswith(CASH_PREFIX) for p in portfolio.positions)
        ):
            paid_out.setdefault(f.account_id, []).append((f.flow_date, f.amount_minor))
    if len(holdings) == 1:  # the receipts do not say which holding paid them
        paid_out[next(iter(holdings))] = [
            (r.receipt_date, r.chf_minor) for r in repository.income_receipts(DISTRIBUTION)
        ]
    sale_fees = sum(s.fees_minor for s in repository.equity_sales() if start < s.sale_date <= end)
    equity = repository.equity_account_id()

    values: dict[str, dict[date, int]] = {}
    about: dict[str, EntryRow] = {}
    for r in rows:
        if r.side != AccountSide.LIABILITY:
            values.setdefault(r.account_id, {})[r.snapshot_date] = r.amount_minor
            about[r.account_id] = r
    unchecked = set(check.unchecked)
    world = world_index(repository)
    found: list[AccountReturn] = []
    counted: dict[str, _Year] = {}
    for account_id, row in sorted(about.items(), key=lambda x: x[1].sort_order):
        mine = values[account_id]
        inside = [v for d, v in mine.items() if start <= d <= end]
        average = round(sum(inside) / len(inside)) if inside else 0

        def unknown(why: str, row: EntryRow = row, average: int = average) -> AccountReturn:
            return AccountReturn(
                row.account_id, row.account_name, row.group_name, None, None, average, why=why
            )

        checked = checks.get(account_id)
        if account_id == pension and average:
            found.append(_pension(repository, row, mine, year, average))
            continue
        if checked is None:
            if row.account_name in unchecked:
                found.append(unknown("no transaction list"))
            continue
        lost = checked.loss and checked.end_minor == 0
        at_cost = row.account_type == "private_equity"  # not a market value: not compared
        if checked.source == NOTHING_RECORDED and account_id not in holdings and not lost:
            found.append(unknown("flows not recorded"))
            continue
        out = [(d, a) for d, a in paid_out.get(account_id, ()) if start < d <= end]
        flows = [*checked.flows, *((d, -a) for d, a in out)]
        rate = money_weighted_return(start, end, checked.start_minor, checked.end_minor, flows)
        portfolio = portfolios.get(account_id)
        ratio = portfolio.weighted_expense_ratio if portfolio else None
        fee_rate = float(ratio) if ratio is not None else None
        result = checked.rest_minor + sum(a for _, a in out)
        in_funds = row.account_type in ("investment", "brokerage", "retirement")
        counted[account_id] = _Year(checked.start_minor, checked.end_minor, flows, result, in_funds)
        found.append(
            AccountReturn(
                account_id,
                row.account_name,
                row.group_name,
                result,
                rate,
                average,
                fee_rate,
                round(average * fee_rate) if fee_rate is not None else None,
                sale_fees if account_id == equity else 0,
                "loss" if lost else "at cost" if at_cost else "",
                not lost and not at_cost,
                row.account_type in ("investment", "brokerage"),
                None
                if lost or at_cost
                else world.same_money(start, end, checked.start_minor, flows),
                in_funds,
            )
        )
    names = {r.account_id: r.account_name for r in rows}
    return ReturnsView(
        year,
        start,
        end,
        tuple(found),
        world.change(start, end),
        tuple(
            (names.get(loan.account_id, "Loan"), float(loan.terms.annual_rate))
            for loan in repository.loans()
        ),
        _together(list(counted.values()), start, end, world),
        _together([y for y in counted.values() if y.in_funds], start, end, world),
        sum(a.rate is None and a.account_id != pension for a in found),
        _hurdle(repository, counted, names, start, end),
    )
