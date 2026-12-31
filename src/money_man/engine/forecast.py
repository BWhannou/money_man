"""Deterministic monthly forecast of every account (ROADMAP Phase 5, docs/forecast.md).

For each account and month, kept separate and auditable:

    closing = opening + income + transfers in - transfers out - spending + valuation change

- income: money from outside (salary into the cash account; the payslip's pension and
  equity-plan contributions and the employer's pension contribution into their accounts;
  SCPI distributions; matching shares as they vest);
- transfers: between own accounts (standing orders to pots and pillar 3a, the investment of
  the cash surplus, the loan principal);
- spending: money leaving (fixed costs, income tax, card spending, loan interest and
  insurance);
- valuation change: the account's annual rate, compounded monthly on the opening balance:
  ``opening x ((1 + rate) ** (1/12) - 1)``.

Sequence of one month m (the first is the month after the latest snapshot):
1. valuation change on every asset (loans follow their schedule instead);
2. salary (x salary factor), the bonus in its month, pension and equity contributions, the
   employer's pension contribution;
3. fixed costs due that month and the card average (x spending factor); Saving fixed costs
   are transfers to their account (or to the allocation when they have none);
4. the SCPI loan: distributions in, interest and insurance out, principal from the cash
   account to the loan (its balance falls by the schedule's principal);
4b. one-off planned flows of the cash projection, in their month;
5. matching shares vesting this month, at today's price grown at the employer-shares rate;
6. the cash surplus, invested across the allocation weights: what is above
   ``CEILING_FACTOR`` x one month of outflows, as long as no month-end of the next 12 months
   then falls below one month of outflows (the Cash projection's rule).

Growth factors step once a year: factor = (1 + growth) ** (whole years since the start).
"""

import json
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date

from ..models.month import Month, month_text
from .cash_projection import CEILING_FACTOR, add_months
from .fixed_costs import SAVING, SPENDING, TAX, FixedCost

METHODS = (
    "interest",
    "equities",
    "employer_shares",
    "pension_2",
    "pension_3a",
    "property",
    "loan",
    "flat",
)
METHOD_LABELS = {
    "interest": "Interest (rate of the account)",
    "equities": "Equities",
    "employer_shares": "Employer shares",
    "pension_2": "Pillar 2",
    "pension_3a": "Pillar 3a",
    "property": "Property (price growth)",
    "loan": "Loan (schedule)",
    "flat": "Unchanged",
}
RETURN_METHODS = ("equities", "employer_shares", "pension_2", "pension_3a", "property")
DEFAULT_RETURNS = {
    "equities": 0.06,
    "employer_shares": 0.06,
    "pension_2": 0.0275,
    "pension_3a": 0.04,
    "property": 0.0,
}
DEFAULT_HORIZON_YEARS = 10
BASELINE, PESSIMISTIC, OPTIMISTIC = "Baseline", "Pessimistic", "Optimistic"
# How the two other scenarios differ from the baseline (added to its rates).
SCENARIO_SHIFTS: dict[str, dict] = {
    PESSIMISTIC: {
        "returns": {
            "equities": -0.02,
            "employer_shares": -0.02,
            "pension_2": -0.015,
            "pension_3a": -0.02,
            "property": -0.01,
        },
        "interest_shift": -0.0025,
        "salary_growth": -0.015,
        "spending_growth": 0.005,
    },
    OPTIMISTIC: {
        "returns": {
            "equities": 0.02,
            "employer_shares": 0.02,
            "pension_2": 0.015,
            "pension_3a": 0.02,
            "property": 0.01,
        },
        "interest_shift": 0.0025,
        "salary_growth": 0.015,
        "spending_growth": -0.005,
    },
}


def default_method(account_type: str, name: str) -> str:
    """The method an account starts with, from its type (editable per account)."""
    if account_type in ("cash", "savings"):
        return "interest"
    if account_type in ("investment", "brokerage"):
        return "equities"
    if account_type == "employee_equity":
        return "employer_shares"
    if account_type == "retirement":
        return "pension_3a" if "3a" in name.lower() else "pension_2"
    if account_type == "real_estate":
        return "property"
    if account_type in ("mortgage", "loan"):
        return "loan"
    return "flat"


def rate_in_name(name: str) -> float | None:
    """The rate written in an account's name: 'Livret A (3%)' -> 0.03."""
    match = re.search(r"\(\s*(\d+(?:[.,]\d+)?)\s*%\s*\)", name)
    return float(match.group(1).replace(",", ".")) / 100 if match else None


@dataclass(frozen=True)
class Assumptions:
    returns: Mapping[str, float] = field(default_factory=lambda: dict(DEFAULT_RETURNS))
    interest_shift: float = 0.0  # added to every interest rate
    salary_growth: float = 0.015
    spending_growth: float = 0.015
    allocation: Mapping[str, float] = field(default_factory=dict)  # account id -> weight
    horizon_years: int = DEFAULT_HORIZON_YEARS

    def to_json(self) -> str:
        return json.dumps(
            {
                "returns": dict(self.returns),
                "interest_shift": self.interest_shift,
                "salary_growth": self.salary_growth,
                "spending_growth": self.spending_growth,
                "allocation": dict(self.allocation),
                "horizon_years": self.horizon_years,
            },
            sort_keys=True,
        )

    @classmethod
    def from_json(cls, text: str) -> "Assumptions":
        data = json.loads(text)
        returns = dict(DEFAULT_RETURNS) | {k: float(v) for k, v in data.get("returns", {}).items()}
        return cls(
            returns=returns,
            interest_shift=float(data.get("interest_shift", 0.0)),
            salary_growth=float(data.get("salary_growth", 0.015)),
            spending_growth=float(data.get("spending_growth", 0.015)),
            allocation={k: float(v) for k, v in data.get("allocation", {}).items()},
            horizon_years=int(data.get("horizon_years", DEFAULT_HORIZON_YEARS)),
        )


def scenario(base: Assumptions, name: str) -> Assumptions:
    """The baseline, or the pessimistic/optimistic variant of it."""
    shift = SCENARIO_SHIFTS.get(name)
    if shift is None:
        return base
    return replace(
        base,
        returns={k: v + shift["returns"].get(k, 0.0) for k, v in base.returns.items()},
        interest_shift=base.interest_shift + shift["interest_shift"],
        salary_growth=base.salary_growth + shift["salary_growth"],
        spending_growth=base.spending_growth + shift["spending_growth"],
    )


@dataclass(frozen=True)
class AccountState:
    id: str
    name: str
    is_asset: bool
    method: str
    rate: float | None  # explicit annual rate, else the scenario's (interest: the name's)
    opening_minor: int  # as stored: positive for an asset or a debt


@dataclass(frozen=True)
class ForecastInputs:
    start: date  # the latest snapshot
    accounts: Sequence[AccountState]
    cash_account_id: str | None
    salary_minor: int = 0  # monthly net pay
    bonus: tuple[int, int] | None = None  # (month number, extra net pay)
    pension_minor: int = 0  # monthly employee pension contribution
    employer_pension_minor: int = 0  # monthly employer pension contribution (not on payslip)
    pension_account_id: str | None = None
    equity_minor: int = 0  # monthly equity-plan contribution
    equity_account_id: str | None = None
    fixed_costs: Sequence[FixedCost] = ()
    card_minor: int = 0  # monthly spending of the cards and Revolut
    card_source: str = "the last 3 complete months"  # where it comes from, in words
    loan_account_id: str | None = None
    loan_months: Mapping[str, tuple[int, int, int]] = field(default_factory=dict)
    # YYYY-MM -> (interest and insurance, principal, closing balance), in CHF
    scpi_monthly_minor: int = 0
    vesting: Sequence[tuple[date, int]] = ()  # (vest date, value at today's price)
    planned: Sequence[tuple[date, int]] = ()  # one-off flows of the cash account (signed)


@dataclass
class Audit:
    """One account's movements over a year, in net-worth terms (a debt is negative, so
    repaying it is a transfer in)."""

    opening: int = 0
    income: int = 0
    transfers_in: int = 0
    transfers_out: int = 0
    spending: int = 0
    valuation: int = 0
    closing: int = 0

    def check(self) -> bool:
        return self.closing == (
            self.opening
            + self.income
            + self.transfers_in
            - self.transfers_out
            - self.spending
            + self.valuation
        )


@dataclass(frozen=True)
class ForecastResult:
    name: str
    assumptions: Assumptions
    months: tuple[str, ...]  # YYYY-MM, month-end values
    balances: tuple[Mapping[str, int], ...]  # per month: account id -> balance (as stored)
    net_worth: tuple[int, ...]
    opening_net_worth: int
    audit: Mapping[tuple[int, str], Audit]  # (year, account id) -> that year's movements
    invested: tuple[int, ...]  # surplus invested each month
    negative_cash_months: tuple[str, ...]
    monthly_audit: Mapping[tuple[str, str], Audit] = field(default_factory=dict)
    # (YYYY-MM, account id) -> that month's movements
    vesting_income: tuple[int, ...] = ()  # per month: matching shares vested

    def saved(self, index: int) -> int:
        """Month ``index``'s income - spending: its saving and investment together (the
        employer's pension contribution and vesting shares are income, as in the cash flow
        statement)."""
        totals = self.month_totals(self.months[index])
        return totals.income - totals.spending

    def saving(self, index: int, saving_ids: Collection[str]) -> int:
        """Month ``index``'s saving as the cash flow statement counts it: the money kept in
        the cash and savings accounts ``saving_ids`` (their change without interest)."""
        month = self.months[index]
        return sum(
            e.income + e.transfers_in - e.transfers_out - e.spending
            for (m, account_id), e in self.monthly_audit.items()
            if m == month and account_id in saving_ids
        )

    def investment(self, index: int, saving_ids: Collection[str]) -> int:
        """Month ``index``'s investment: income - spending - saving."""
        return self.saved(index) - self.saving(index, saving_ids)

    def month_totals(self, month: str) -> Audit:
        """The month's movements of all accounts together, in net-worth terms: transfers
        between own accounts cancel out, so the change in net worth is income - spending +
        valuation change."""
        total = Audit()
        for (m, _), e in self.monthly_audit.items():
            if m == month:
                total.opening += e.opening
                total.income += e.income
                total.transfers_in += e.transfers_in
                total.transfers_out += e.transfers_out
                total.spending += e.spending
                total.valuation += e.valuation
                total.closing += e.closing
        return total

    def year_end(self, year: int) -> int | None:
        """Net worth at the last forecast month of ``year``."""
        found = [
            nw
            for m, nw in zip(self.months, self.net_worth, strict=True)
            if Month.parse(m).year == year
        ]
        return found[-1] if found else None


def _monthly(rate: float) -> float:
    return (1 + rate) ** (1 / 12) - 1


def rate_for(account: AccountState, a: Assumptions) -> float:
    if account.method in ("loan", "flat"):
        return 0.0
    if account.method == "interest":
        base = account.rate if account.rate is not None else rate_in_name(account.name) or 0.0
        return max(base + a.interest_shift, 0.0)
    if account.rate is not None:
        return account.rate
    return a.returns.get(account.method, 0.0)


def forecast(inputs: ForecastInputs, a: Assumptions, name: str = BASELINE) -> ForecastResult:
    accounts = {acc.id: acc for acc in inputs.accounts}
    balance = {acc.id: acc.opening_minor for acc in inputs.accounts}
    sign = {acc.id: 1 if acc.is_asset else -1 for acc in inputs.accounts}
    rates = {acc.id: _monthly(rate_for(acc, a)) for acc in inputs.accounts}
    cash = inputs.cash_account_id if inputs.cash_account_id in accounts else None
    weights = {k: w for k, w in a.allocation.items() if k in accounts and w > 0 and k != cash}
    total_weight = sum(weights.values())
    n_months = a.horizon_years * 12
    # One-off flows by month; those still to come in the start month fall in the first month.
    first_month = str(Month.of(inputs.start) + 1)
    planned = [
        (max(month_text(flow_date), first_month), amount)
        for flow_date, amount in inputs.planned
        if flow_date > inputs.start
    ]

    months: list[str] = []
    balances: list[dict[str, int]] = []
    net_worth: list[int] = []
    invested: list[int] = []
    vested: list[int] = []
    negative: list[str] = []
    audit: dict[tuple[int, str], Audit] = {}
    monthly: dict[tuple[str, str], Audit] = {}

    def entry(year: int, account_id: str) -> Audit:
        if (year, account_id) not in audit:
            audit[(year, account_id)] = Audit(opening=balance[account_id] * sign[account_id])
        return audit[(year, account_id)]

    def outflow_of(month: str, spend: float) -> int:
        due = [
            c for c in inputs.fixed_costs if c.due(Month.parse(month)) and c.kind in (SPENDING, TAX)
        ]
        loan = inputs.loan_months.get(month, (0, 0, 0))
        return (
            round(sum(c.amount_minor for c in due) * spend)
            + round(inputs.card_minor * spend)
            + loan[0]
            + loan[1]
            - inputs.scpi_monthly_minor
        )

    def cash_change(m: int) -> int:
        """What month ``m`` adds to the cash account, without transfers of the surplus."""
        month = Month.of(inputs.start) + m
        years = (m - 1) // 12
        pay = inputs.salary_minor
        if inputs.bonus and month.number == inputs.bonus[0]:
            pay += inputs.bonus[1]
        saving = [c for c in inputs.fixed_costs if c.kind == SAVING]
        orders = sum(c.amount_minor for c in saving if c.due(month))
        one_off = sum(amount for flow_month, amount in planned if flow_month == str(month))
        out = outflow_of(str(month), (1 + a.spending_growth) ** years)
        return round(pay * (1 + a.salary_growth) ** years) - out - orders + one_off

    cash_ahead = [cash_change(m) for m in range(1, n_months + 13)]  # [0]: the first month

    for m in range(1, n_months + 1):
        day = add_months(inputs.start.replace(day=1), m)
        month = month_text(day)
        year = day.year
        years = (m - 1) // 12
        salary_factor = (1 + a.salary_growth) ** years
        spend = (1 + a.spending_growth) ** years
        for account_id in balance:
            entry(year, account_id)
            monthly[(month, account_id)] = Audit(opening=balance[account_id] * sign[account_id])

        def move(
            account_id: str | None, amount: int, kind: str, year: int = year, month: str = month
        ) -> None:
            if account_id is None or account_id not in balance or amount == 0:
                return
            balance[account_id] += amount * sign[account_id]
            for e in (audit[(year, account_id)], monthly[(month, account_id)]):
                if kind == "income":
                    e.income += amount
                elif kind == "spending":
                    e.spending -= amount
                elif kind == "valuation":
                    e.valuation += amount
                elif amount > 0:
                    e.transfers_in += amount
                else:
                    e.transfers_out -= amount

        # 1. Valuation change.
        for account_id, acc in accounts.items():
            if acc.is_asset and rates[account_id]:
                move(account_id, round(balance[account_id] * rates[account_id]), "valuation")
        # 2. Salary, bonus, payslip contributions.
        move(cash, round(inputs.salary_minor * salary_factor), "income")
        if inputs.bonus and day.month == inputs.bonus[0]:
            move(cash, round(inputs.bonus[1] * salary_factor), "income")
        move(inputs.pension_account_id, round(inputs.pension_minor * salary_factor), "income")
        employer = round(inputs.employer_pension_minor * salary_factor)
        move(inputs.pension_account_id, employer, "income")
        vested_now = 0
        move(inputs.equity_account_id, round(inputs.equity_minor * salary_factor), "income")
        # 3. Fixed costs and card spending.
        for cost in inputs.fixed_costs:
            if not cost.due(Month.parse(month)):
                continue
            if cost.kind == SAVING:
                target = cost.target_account_id
                if target in balance:
                    move(cash, -cost.amount_minor, "transfer")
                    move(target, cost.amount_minor, "transfer")
                else:
                    _invest(cost.amount_minor, cash, weights, total_weight, move)
            else:
                move(cash, -round(cost.amount_minor * spend), "spending")
        move(cash, -round(inputs.card_minor * spend), "spending")
        # 4. The SCPI loan.
        if inputs.loan_account_id in balance and month in inputs.loan_months:
            interest, principal, closing = inputs.loan_months[month]
            loan = inputs.loan_account_id
            move(cash, inputs.scpi_monthly_minor, "income")
            move(cash, -interest, "spending")
            move(cash, -principal, "transfer")
            move(loan, principal, "transfer")  # a debt repaid: its balance falls
            # The schedule's closing balance wins; a rounding or exchange-rate gap is a
            # valuation change of the debt.
            move(loan, balance[loan] - closing, "valuation")
        elif inputs.scpi_monthly_minor:
            move(cash, inputs.scpi_monthly_minor, "income")
        # 4b. One-off planned flows (the cash projection's: a tax bill, a refund).
        for flow_month, amount in planned:
            if flow_month == month:
                move(cash, amount, "income" if amount > 0 else "spending")
        # 5. Vesting.
        for vest_date, value in inputs.vesting:
            if month_text(vest_date) == month:
                grown = value * (1 + a.returns.get("employer_shares", 0.0)) ** (
                    (vest_date - inputs.start).days / 365.25
                )
                move(inputs.equity_account_id, round(grown), "income")
                if inputs.equity_account_id in balance:
                    vested_now += round(grown)
        # 6. Surplus above the ceiling, invested.
        surplus = 0
        if cash is not None and total_weight:
            ahead = [outflow_of(str(Month.of(day) + k), spend) for k in range(12)]
            reserve = max(sum(ahead) / 12, 0)
            later = lowest = balance[cash]  # the month-ends to come, before any transfer
            for net in cash_ahead[m : m + 12]:
                later += net
                lowest = min(lowest, later)
            surplus = max(
                min(balance[cash] - round(CEILING_FACTOR * reserve), lowest - round(reserve)), 0
            )
            if surplus:
                _invest(surplus, cash, weights, total_weight, move)
        if cash is not None and balance[cash] < 0:
            negative.append(month)

        for account_id in balance:
            audit[(year, account_id)].closing = balance[account_id] * sign[account_id]
            monthly[(month, account_id)].closing = balance[account_id] * sign[account_id]
        months.append(month)
        balances.append(dict(balance))
        net_worth.append(sum(balance[k] * sign[k] for k in balance))
        invested.append(surplus)
        vested.append(vested_now)

    opening_nw = sum(acc.opening_minor * sign[acc.id] for acc in inputs.accounts)
    return ForecastResult(
        name,
        a,
        tuple(months),
        tuple(balances),
        tuple(net_worth),
        opening_nw,
        audit,
        tuple(invested),
        tuple(negative),
        monthly,
        tuple(vested),
    )


def _invest(
    amount: int, cash: str | None, weights: Mapping[str, float], total: float, move
) -> None:
    """Move ``amount`` from cash across the weights; the rounding rest goes to the last."""
    if not total or amount <= 0:
        return
    move(cash, -amount, "transfer")
    left = amount
    items = sorted(weights.items())
    for i, (account_id, weight) in enumerate(items):
        part = left if i == len(items) - 1 else round(amount * weight / total)
        left -= part
        move(account_id, part, "transfer")
