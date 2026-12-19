"""A personal cash flow statement for a period: what was earned, and the three roles of what
it went to (docs/cash_flow.md).

    Income
      gross salary - social charges - withholding tax - pension - equity plan - other = net pay
      + SCPI distributions + other income (transactions in an income category)
                                                                      = cash income
      - income tax paid outside the payslip (ordinary taxation)       = cash income after tax
      + pension and equity plan (deducted from pay)
      + the employer's pension contribution + matching shares vested  = after-tax income
    Spending (living)
      fixed costs by category + card spending by category
      + loan interest and insurance                                   = spending
    Saving (safety): money kept in cash and savings accounts
      standing orders into savings accounts + the rest kept in cash   = saving
    Investment (future freedom): money put anywhere else
      pension (employee and employer) + equity plan + matching shares vested
      + standing orders into other accounts (pillar 3a, investment accounts)
      + investment buys less sales + loan principal repaid            = investment

Income (after tax, with the employer's money) = spending + saving + investment: the three
uses are shown the same way, as positive amounts (a negative one went backwards, e.g. more
investments sold than bought). Saving is what remains of the cash income
after the ordinary tax, the spending and every outflow to investments. The employer's money
(pension contribution, vested matching shares) is income and investment: it never passes
through cash. Unvested matching shares are contingent: not counted until they vest.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

SAVING_ACCOUNT_TYPES = frozenset({"cash", "savings"})  # money there is saving; elsewhere,
# investment


@dataclass(frozen=True)
class PeriodInputs:
    payslip_count: int = 0
    gross_minor: int = 0
    social_excl_pension_minor: int = 0
    tax_minor: int = 0
    pension_minor: int = 0
    equity_minor: int = 0
    other_deductions_minor: int = 0
    net_pay_minor: int = 0
    scpi_minor: int = 0
    other_income_minor: int = 0
    spending: tuple[tuple[str, int], ...] = ()  # card: (category, amount spent)
    fixed: tuple[tuple[str, int], ...] = ()  # fixed costs due: (category, amount)
    fixed_saving_minor: int = 0  # standing orders into cash and savings accounts
    fixed_investing_minor: int = 0  # standing orders into other accounts, e.g. pillar 3a
    ordinary_tax_minor: int = 0  # income tax paid outside the payslip
    loan_interest_insurance_minor: int = 0
    loan_principal_minor: int = 0
    net_buys_minor: int = 0  # buys - sales in investment accounts (not cash or savings),
    # the equity plan's share sales included
    employer_pension_minor: int = 0  # the employer's pillar 2 contribution
    vested_minor: int = 0  # matching shares delivered at vesting, at that day's price
    uncategorized_inflow_minor: int = 0  # money in without a category: not counted
    # Spent through Revolut and Wise (trips, one-off payments), estimated: what went in
    # (card top-ups, Wise) - what came back - the loan repayment + the SCPI distributions
    trips_minor: int = 0


@dataclass(frozen=True)
class Line:
    section: str  # income, spending, saving, investment
    label: str
    amount_minor: int
    total: bool = False
    detail: bool = False  # a breakdown line, shown indented and muted
    group: str = ""  # tells apart a fixed-cost and a card category of the same name


@dataclass(frozen=True)
class Statement:
    lines: tuple[Line, ...]
    after_tax_income_minor: int
    spending_minor: int
    saving_minor: int
    investment_minor: int

    def _share(self, part: int) -> Decimal | None:
        if self.after_tax_income_minor <= 0:
            return None
        return Decimal(part) / Decimal(self.after_tax_income_minor)

    @property
    def spending_rate(self) -> Decimal | None:
        return self._share(self.spending_minor)

    @property
    def saving_rate(self) -> Decimal | None:
        return self._share(self.saving_minor)

    @property
    def investment_rate(self) -> Decimal | None:
        return self._share(self.investment_minor)

    def rate(self, role: str) -> Decimal | None:
        """The share of after-tax income of ``role``: spending, saving or investment."""
        return {
            "spending": self.spending_rate,
            "saving": self.saving_rate,
            "investment": self.investment_rate,
        }[role]


def statement(p: PeriodInputs) -> Statement:
    cash_income = p.net_pay_minor + p.scpi_minor + p.other_income_minor
    cash_after_tax = cash_income - p.ordinary_tax_minor
    from_pay = p.pension_minor + p.equity_minor
    after_tax = cash_after_tax + from_pay + p.employer_pension_minor + p.vested_minor
    card_spending = sum(amount for _, amount in p.spending)
    fixed_spending = sum(amount for _, amount in p.fixed)
    spending = fixed_spending + card_spending + p.trips_minor + p.loan_interest_insurance_minor
    investment = (
        from_pay
        + p.employer_pension_minor
        + p.vested_minor
        + p.fixed_investing_minor
        + p.net_buys_minor
        + p.loan_principal_minor
    )
    saving = after_tax - spending - investment
    lines = [
        Line("income", "Gross salary", p.gross_minor),
        Line("income", "Social charges", -p.social_excl_pension_minor, detail=True),
        Line("income", "Withholding tax", -p.tax_minor, detail=True),
        Line("income", "Pension contribution", -p.pension_minor, detail=True),
        Line("income", "Equity plan contribution", -p.equity_minor, detail=True),
    ]
    if p.other_deductions_minor:
        lines.append(Line("income", "Other payslip items", -p.other_deductions_minor, detail=True))
    lines += [
        Line("income", "Net pay", p.net_pay_minor, total=True),
        Line("income", "SCPI distributions", p.scpi_minor),
        Line("income", "Other income", p.other_income_minor),
        Line("income", "Cash income", cash_income, total=True),
        Line("income", "Income tax (ordinary taxation)", -p.ordinary_tax_minor),
        Line("income", "Cash income after tax", cash_after_tax, total=True),
        Line("income", "Pension and equity plan (deducted from pay)", from_pay),
        Line("income", "Employer pension contribution", p.employer_pension_minor),
        Line("income", "Matching shares vested (after the tax withheld)", p.vested_minor),
        Line("income", "After-tax income", after_tax, total=True),
    ]
    lines += [
        Line("spending", name, amount, detail=True, group="fixed")
        for name, amount in sorted(p.fixed, key=lambda item: -item[1])
    ]
    lines.append(Line("spending", "Fixed costs", fixed_spending))
    lines += [
        Line("spending", name, amount, detail=True, group="card")
        for name, amount in sorted(p.spending, key=lambda item: -item[1])
    ]
    lines.append(Line("spending", "Credit card", card_spending))
    if p.trips_minor:
        lines.append(Line("spending", "Trips and one-off (Revolut, estimate)", p.trips_minor))
    lines += [
        Line("spending", "SCPI loan interest and insurance", p.loan_interest_insurance_minor),
        Line("spending", "Spending", spending, total=True),
        Line("saving", "Standing orders into savings accounts", p.fixed_saving_minor),
        Line("saving", "Kept in cash (the rest)", saving - p.fixed_saving_minor),
        Line("saving", "Saving", saving, total=True),
        Line("investment", "Pension contribution", p.pension_minor),
        Line("investment", "Employer pension contribution", p.employer_pension_minor),
        Line("investment", "Equity plan contribution", p.equity_minor),
        Line("investment", "Matching shares vested", p.vested_minor),
        Line("investment", "Pillar 3a and other standing orders", p.fixed_investing_minor),
        Line("investment", "Investment buys less sales", p.net_buys_minor),
        Line("investment", "SCPI loan principal repaid", p.loan_principal_minor),
        Line("investment", "Investment", investment, total=True),
    ]
    return Statement(tuple(lines), after_tax, spending, saving, investment)


def _sum_pairs(groups: Sequence[tuple[tuple[str, int], ...]]) -> tuple[tuple[str, int], ...]:
    totals: dict[str, int] = {}
    for group in groups:
        for name, amount in group:
            totals[name] = totals.get(name, 0) + amount
    return tuple(totals.items())


def add(periods: Sequence[PeriodInputs]) -> PeriodInputs:
    """Sum months into one period (e.g. the year to date)."""
    fields = [
        "payslip_count",
        "gross_minor",
        "social_excl_pension_minor",
        "tax_minor",
        "pension_minor",
        "equity_minor",
        "other_deductions_minor",
        "net_pay_minor",
        "scpi_minor",
        "other_income_minor",
        "loan_interest_insurance_minor",
        "loan_principal_minor",
        "net_buys_minor",
        "uncategorized_inflow_minor",
        "ordinary_tax_minor",
        "fixed_saving_minor",
        "fixed_investing_minor",
        "employer_pension_minor",
        "vested_minor",
        "trips_minor",
    ]
    totals = {name: sum(getattr(p, name) for p in periods) for name in fields}
    return PeriodInputs(
        **totals,
        spending=_sum_pairs([p.spending for p in periods]),
        fixed=_sum_pairs([p.fixed for p in periods]),
    )
