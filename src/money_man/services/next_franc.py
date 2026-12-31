"""The Finance screen's Next franc section: the loan and its conditions, and five uses of the
same amount at the Forecast scenarios' rates (docs/finance.md)."""

import json
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from ..data.repository import Repository
from ..engine.forecast import AccountState, rate_for, scenario
from ..engine.freedom import freedom, years_between
from ..engine.next_franc import (
    FREE,
    GOOD,
    RETIREMENT,
    LoanConditions,
    Use,
    grow,
    repaid_early,
    repayment_penalty,
)
from ..engine.real_estate import Operation
from ..engine.tax import TaxReturn, marginal_rate, saved_by
from ..models.money import round_to_minor
from .forecast import forecast_inputs
from .freedom import SCENARIOS, freedom_view, load_settings
from .real_estate import real_estate_summary
from .tax import tax_view

CONDITIONS_KEY = "loan.conditions"  # JSON {account_id: {"free": "...", "penalty": "..."}}
DEFAULT_MINOR = 5000_00  # an example, changed on the screen


@dataclass(frozen=True)
class NextFrancView:
    amount_minor: int
    end: date  # the end of the Freedom target year
    loan: Operation | None  # the holding with a loan, if any
    conditions: LoanConditions | None
    uses: tuple[Use, ...]
    repaid: Decimal | None  # the amount in the loan's currency
    months_sooner: int
    interest_saved: Decimal
    freedom_moves: tuple[str, ...] | None  # uses that bring the date closer; None: no date yet


def loan_conditions(repository: Repository, account_id: str) -> LoanConditions | None:
    stored = json.loads(repository.get_setting(CONDITIONS_KEY) or "{}").get(account_id)
    return LoanConditions(Decimal(stored["free"]), Decimal(stored["penalty"])) if stored else None


def save_loan_conditions(
    repository: Repository, account_id: str, conditions: LoanConditions
) -> None:
    stored = json.loads(repository.get_setting(CONDITIONS_KEY) or "{}")
    stored[account_id] = {"free": str(conditions.free), "penalty": str(conditions.penalty)}
    repository.set_setting(CONDITIONS_KEY, json.dumps(stored))


def financed(repository: Repository, today: date | None = None) -> Operation | None:
    """The first holding with a loan still running (the app knows of one)."""
    for view in real_estate_summary(repository, today):
        op = view.operation
        if op.loan is not None and op.loan_status is not None and op.loan_status.balance > 0:
            return op
    return None


def next_franc_view(
    repository: Repository, amount_minor: int = DEFAULT_MINOR, today: date | None = None
) -> NextFrancView | None:
    today = today or date.today()
    start = forecast_inputs(repository, today)
    tax = tax_view(repository)
    if start is None or tax is None:
        return None
    end = load_settings(repository).target(today)
    years = years_between(today, end)
    base = repository.forecast_assumptions()
    cases = [scenario(base, name) for name in SCENARIOS]
    types = {a.id: a.account_type for a in repository.list_accounts()}

    def largest(accounts: list[AccountState]) -> AccountState | None:
        return max(accounts, key=lambda a: a.opening_minor, default=None)

    def grown(account: AccountState, extra: int = 0) -> tuple[int, ...]:
        return tuple(grow(amount_minor, rate_for(account, c), years) + extra for c in cases)

    uses: list[Use] = []
    loan = financed(repository, today)
    conditions = None
    repaid: Decimal | None = None
    sooner, saved = 0, Decimal(0)
    if loan is not None and loan.loan is not None and loan.loan_status is not None:
        conditions = loan_conditions(repository, loan.loan.account_id)
        rate = Decimal(1) if loan.loan.currency == "CHF" else loan.rate
        state = loan.loan_status
        detail, values = f"no {loan.loan.currency}/CHF rate", None
        if rate:
            repaid = Decimal(amount_minor) / 100 / rate
            if repaid > state.balance:
                detail, repaid = "more than is owed", None
            else:
                fee = repayment_penalty(repaid, conditions) if conditions else Decimal(0)
                fee_minor = round_to_minor(fee * rate)[0]
                monthly = float(loan.loan.terms.monthly_rate)
                worth = grow(amount_minor - fee_minor, monthly, years * 12)
                values = (worth,) * len(cases)
                detail = f"certain, in {loan.loan.currency}"
                if conditions is None:
                    detail += "; penalty not known"
                elif fee_minor:
                    detail += f"; penalty {round(fee_minor / 100)} at most"
                if state.monthly_payment and state.current_month is not None:
                    sooner, saved = repaid_early(
                        state.balance, state.monthly_payment, loan.loan.terms.monthly_rate, repaid
                    )
        uses.append(Use("Repay the loan", detail, None, values, GOOD, "not in Freedom"))

    last = tax.last
    pension_3a = largest([a for a in start.accounts if a.is_asset and a.method == "pension_3a"])
    pension_2 = next((a for a in start.accounts if a.id == start.pension_account_id), None)

    def deducted(name: str, account: AccountState, room: int | None) -> Use:
        """Paid in, with the tax saved kept as cash."""
        if last is None:
            detail, tax_saved, values = "enter the last return", None, None
        elif room is None:
            detail, tax_saved, values = "enter the largest buy-in", None, None
        else:
            detail = f"room left: {round(room / 100):,}".replace(",", "'")
            paid = min(amount_minor, room)
            # The tables move by CHF 100 of income: too coarse for a small amount.
            small = paid < 1000_00
            tax_saved = (
                round(paid * marginal_rate(last, tax.year))
                if small
                else saved_by(last, tax.year, paid)
            )
            values = grown(account, tax_saved) if amount_minor <= room else None
        counts = "counts, except the tax saved"
        return Use(name, detail, tax_saved, values, RETIREMENT, counts)

    if pension_3a:
        uses.append(deducted("Pillar 3a", pension_3a, tax.room_3a_minor))
    if pension_2:
        room = last.buy_in_minor if isinstance(last, TaxReturn) else None
        uses.append(deducted("Pension fund buy-in", pension_2, room))
    freedom_now = freedom_view(repository, today)
    counted = {h.id for h in freedom_now.baseline.inputs.holdings} if freedom_now else set()

    def in_freedom(account: AccountState) -> str:
        return "counts for Freedom" if account.id in counted else "not in Freedom"

    fund = largest([a for a in start.accounts if types.get(a.id) == "investment"])
    if fund:
        uses.append(
            Use(
                "Invest by the rule",
                f"{fund.name}, markets",
                0,
                grown(fund),
                FREE,
                in_freedom(fund),
            )
        )
    cash = next((a for a in start.accounts if a.id == start.cash_account_id), None)
    if cash:
        uses.append(Use("Keep as cash", cash.name, 0, grown(cash), FREE, in_freedom(cash)))

    moves: tuple[str, ...] | None = None
    if freedom_now is not None:
        now = freedom_now.baseline
        placed = {"Pillar 3a": pension_3a, "Pension fund buy-in": pension_2}
        placed |= {"Invest by the rule": fund, "Keep as cash": cash}
        found = []
        for use in uses:
            account = placed.get(use.name)
            if account is None or use.values_minor is None or account.id not in counted:
                continue
            holdings = [
                replace(h, value_minor=h.value_minor + amount_minor) if h.id == account.id else h
                for h in now.inputs.holdings
            ]
            then = freedom(replace(now.inputs, holdings=holdings), now.name).reached
            if then is not None and (now.reached is None or then < now.reached):
                found.append(use.name)
        moves = tuple(found)
    return NextFrancView(
        amount_minor, end, loan, conditions, tuple(uses), repaid, sooner, saved, moves
    )
