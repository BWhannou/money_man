"""A personal cash flow statement for a period: what was earned, spent and saved.

    Income
      gross salary - social charges - withholding tax - pension - equity plan - other = net pay
      + SCPI distributions + other income (transactions in an income category)
                                                                      = cash income
      - income tax paid outside the payslip (ordinary taxation)       = cash income after tax
    Spending
      fixed costs by category + card spending by category
      + loan interest and insurance                                   = spending
    Saved and invested
      pension + equity plan (from salary) + fixed saving (pillar 3a)
      + investment buys - sales + loan principal repaid + left in cash = saved

After-tax income = net pay + pension + equity plan + SCPI + other income - ordinary income
tax: the pension and equity-plan contributions are saved, not spent. Saved = after-tax
income - spending, so the statement balances by construction; "left in cash" is what remains
of the cash income after the ordinary tax, spending, fixed saving, buys and the loan
principal.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal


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
    fixed_saving_minor: int = 0  # paid into savings outside the payslip, e.g. pillar 3a
    ordinary_tax_minor: int = 0  # income tax paid outside the payslip
    loan_interest_insurance_minor: int = 0
    loan_principal_minor: int = 0
    net_buys_minor: int = 0  # investment buys - sales
    uncategorized_inflow_minor: int = 0  # money in without a category: not counted


@dataclass(frozen=True)
class Line:
    section: str  # income, spending, saved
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
    saved_minor: int
    left_in_cash_minor: int

    @property
    def saving_rate(self) -> Decimal | None:
        if self.after_tax_income_minor <= 0:
            return None
        return Decimal(self.saved_minor) / Decimal(self.after_tax_income_minor)


def statement(p: PeriodInputs) -> Statement:
    cash_income = p.net_pay_minor + p.scpi_minor + p.other_income_minor
    after_tax = cash_income - p.ordinary_tax_minor + p.pension_minor + p.equity_minor
    card_spending = sum(amount for _, amount in p.spending)
    fixed_spending = sum(amount for _, amount in p.fixed)
    spending = fixed_spending + card_spending + p.loan_interest_insurance_minor
    saved = after_tax - spending
    left = (
        cash_income
        - p.ordinary_tax_minor
        - spending
        - p.fixed_saving_minor
        - p.net_buys_minor
        - p.loan_principal_minor
    )
    lines = [
        Line("income", "Gross salary", p.gross_minor),
        Line("income", "Social charges", -p.social_excl_pension_minor, detail=True),
        Line("income", "Withholding tax", -p.tax_minor, detail=True),
        Line("income", "Pension contribution (saved)", -p.pension_minor, detail=True),
        Line("income", "Equity plan contribution (saved)", -p.equity_minor, detail=True),
    ]
    if p.other_deductions_minor:
        lines.append(Line("income", "Other payslip items", -p.other_deductions_minor, detail=True))
    lines += [
        Line("income", "Net pay", p.net_pay_minor, total=True),
        Line("income", "SCPI distributions", p.scpi_minor),
        Line("income", "Other income", p.other_income_minor),
        Line("income", "Cash income", cash_income, total=True),
        Line("income", "Income tax (ordinary taxation)", -p.ordinary_tax_minor),
        Line("income", "Cash income after tax", cash_income - p.ordinary_tax_minor, total=True),
    ]
    lines += [
        Line("spending", name, -amount, detail=True, group="fixed")
        for name, amount in sorted(p.fixed, key=lambda item: -item[1])
    ]
    lines.append(Line("spending", "Fixed costs", -fixed_spending))
    lines += [
        Line("spending", name, -amount, detail=True, group="card")
        for name, amount in sorted(p.spending, key=lambda item: -item[1])
    ]
    lines += [
        Line("spending", "Credit card", -card_spending),
        Line("spending", "SCPI loan interest and insurance", -p.loan_interest_insurance_minor),
        Line("spending", "Spending", -spending, total=True),
        Line("saved", "Pension contribution", p.pension_minor),
        Line("saved", "Equity plan contribution", p.equity_minor),
        Line("saved", "Pillar 3a and other fixed saving", p.fixed_saving_minor),
        Line("saved", "Investment buys less sales", p.net_buys_minor),
        Line("saved", "SCPI loan principal repaid", p.loan_principal_minor),
        Line("saved", "Left in cash", left),
        Line("saved", "Saved", saved, total=True),
    ]
    return Statement(tuple(lines), after_tax, spending, saved, left)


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
    ]
    totals = {name: sum(getattr(p, name) for p in periods) for name in fields}
    return PeriodInputs(
        **totals,
        spending=_sum_pairs([p.spending for p in periods]),
        fixed=_sum_pairs([p.fixed for p in periods]),
    )
