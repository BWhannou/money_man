"""Income and wealth tax of a single person in the canton of Vaud, from the official tables
(docs/finance.md, "Tax"), and what a deduction saves. All amounts in minor units (centimes);
incomes and wealth are taken in francs, as the tables do."""

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

# (from this income in CHF, the base tax there in centimes, centimes per further CHF 100).
Bracket = tuple[int, int, float]

# Vaud, "Barème de l'impôt sur le revenu 2026", coefficient 100 %.
VAUD_INCOME: tuple[Bracket, ...] = (
    (0, 0, 100),
    (1600, 1600, 200),
    (3400, 5200, 300),
    (5100, 10300, 400),
    (8300, 23100, 500),
    (11900, 41100, 600),
    (15100, 60300, 700),
    (23600, 119800, 800),
    (40500, 255000, 900),
    (57200, 405300, 1000),
    (74400, 577300, 1100),
    (91200, 762100, 1200),
    (108100, 964900, 1250),
    (135000, 1301150, 1300),
    (162000, 1652150, 1350),
    (192500, 2063900, 1400),
    (223000, 2490900, 1450),
    (256000, 2969400, 1500),
    (291700, 3504900, 1550),
)
# Direct federal tax 2026, single person (form 58c).
FEDERAL_INCOME: tuple[Bracket, ...] = (
    (18500, 2541, 77),
    (33200, 13860, 88),
    (43500, 22920, 264),
    (58000, 61200, 297),
    (76100, 114957, 293),
    (76200, 115250, 594),
    (82000, 149702, 593),
    (82100, 150295, 660),
    (108900, 327175, 880),
    (141500, 614055, 1100),
    (185100, 1093655, 1320),
    (793900, 9129815, 1150),
)
# Vaud, "Barème de l'impôt sur la fortune 2026": nothing below CHF 50'000.
VAUD_WEALTH: tuple[Bracket, ...] = (
    (50000, 2295, 9.7),
    (95000, 6660, 16.9),
    (177000, 20520, 24.2),
    (355000, 63595, 31.5),
    (711000, 175735, 33.9),
)
CANTON = 1.55  # the canton's yearly coefficient
# The canton's own part is reduced: (income, wealth). The last year known goes on.
REDUCTIONS = {2025: (0.04, 0.0), 2026: (0.05, 0.0), 2027: (0.12, 0.12)}
# The most a salaried person with a pension fund may pay into the pillar 3a, CHF.
MAX_3A = {2025: 7258, 2026: 7258}


def _latest[T](values: dict[int, T], year: int) -> T:
    """The year's value, else the last one known before it (or the first)."""
    known = [y for y in values if y <= year]
    return values[max(known) if known else min(values)]


def base_tax(brackets: Sequence[Bracket], amount: float, step: int = 100) -> float:
    """The table's tax in centimes; the amount is rounded down to the table's step."""
    taxable = int(amount // step * step)
    index = bisect_right([b[0] for b in brackets], taxable) - 1
    if index < 0:
        return 0.0
    start, tax, rate = brackets[index]
    return tax + (taxable - start) / 100 * rate


def max_3a_minor(year: int) -> int:
    return _latest(MAX_3A, year) * 100


@dataclass(frozen=True)
class TaxReturn:
    """The figures typed from the last return, or from its final assessment."""

    year: int
    income_minor: int  # taxable income, canton and commune
    federal_income_minor: int
    wealth_minor: int
    tax_minor: int  # canton, commune and federal together
    commune: float  # the commune's coefficient, e.g. 0.70
    withheld_minor: int = 0  # already taken from the salary
    buy_in_minor: int | None = None  # the pension certificate's largest buy-in
    final: bool = False


def income_tax(year: int, income_minor: float, federal_minor: float, commune: float) -> int:
    """Canton, commune and federal tax of a year on these taxable incomes."""
    canton = CANTON * (1 - _latest(REDUCTIONS, year)[0])
    vaud = base_tax(VAUD_INCOME, income_minor / 100) * (canton + commune)
    return round(vaud + base_tax(FEDERAL_INCOME, federal_minor / 100))


def wealth_tax(year: int, wealth_minor: int, commune: float) -> int:
    canton = CANTON * (1 - _latest(REDUCTIONS, year)[1])
    return round(base_tax(VAUD_WEALTH, wealth_minor / 100, 1000) * (canton + commune))


def saved_by(last: TaxReturn, year: int, deduction_minor: int) -> int:
    """The tax a further deduction saves, from the last return's incomes."""
    full = income_tax(year, last.income_minor, last.federal_income_minor, last.commune)
    less = income_tax(
        year,
        max(0, last.income_minor - deduction_minor),
        max(0, last.federal_income_minor - deduction_minor),
        last.commune,
    )
    return full - less


def already_saved(last: TaxReturn, year: int, deducted_minor: int) -> int:
    """The tax saved by a deduction the return's incomes already count."""
    without = income_tax(
        year,
        last.income_minor + deducted_minor,
        last.federal_income_minor + deducted_minor,
        last.commune,
    )
    return without - income_tax(year, last.income_minor, last.federal_income_minor, last.commune)


def marginal_rate(last: TaxReturn, year: int) -> float:
    """The tax on the next francs earned, measured over CHF 1'000 more."""
    return already_saved(last, year, 1000_00) / 1000_00
