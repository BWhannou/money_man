"""A real-estate holding's distributions against the cost of its loan, in CHF, and what the
exchange rate changed (Real estate screen, docs/real_estate_carry.md).

Per calendar year of payment:

- distributions: in the holding's currency, and in CHF at the rate of their payment day;
- cost of the capital: the loan's interest and insurance, at each month's rate;
- principal repaid: not a cost (it builds equity), but money added all the same;
- you add = cost + principal - distributions (positive: money put in from your pocket);
- rate effect = you add at the actual rates - you add at the reference rate (the rate at
  purchase): negative when the exchange rate made the operation lighter.

Balance sheet: the loan and the holding's value at today's rate against the reference rate.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .loan import LoanMonth


@dataclass(frozen=True)
class Receipt:
    day: date
    amount: Decimal  # in the holding's currency
    chf: Decimal  # at the rate of its payment day


@dataclass(frozen=True)
class CarryYear:
    year: int
    months: int  # loan months counted (12 for a full year)
    rate: Decimal  # average of the months' rates
    distributions: Decimal  # in the currency
    distributions_chf: Decimal
    payments: int  # distributions received
    cost: Decimal  # interest + insurance, in the currency
    cost_chf: Decimal
    principal: Decimal
    principal_chf: Decimal
    added_reference_chf: Decimal  # you add, at the reference rate

    @property
    def net_chf(self) -> Decimal:
        """Distributions minus interest and insurance."""
        return self.distributions_chf - self.cost_chf

    @property
    def coverage(self) -> Decimal | None:
        """How many times the distributions paid interest and insurance."""
        return self.distributions_chf / self.cost_chf if self.cost_chf else None

    @property
    def added(self) -> Decimal:
        return self.cost + self.principal - self.distributions

    @property
    def added_chf(self) -> Decimal:
        return self.cost_chf + self.principal_chf - self.distributions_chf

    @property
    def rate_effect_chf(self) -> Decimal:
        return self.added_chf - self.added_reference_chf


def rate_on(rates: dict[str, Decimal], month: str) -> Decimal | None:
    """The rate of ``month`` (YYYY-MM), else the latest month before it."""
    if month in rates:
        return rates[month]
    earlier = [m for m in rates if m <= month]
    return rates[max(earlier)] if earlier else None


def carry_years(
    receipts: Iterable[Receipt],
    loan_rows: Iterable[LoanMonth],
    rates: dict[str, Decimal],
    reference: Decimal,
    until: date,
) -> list[CarryYear]:
    """Each calendar year up to ``until`` (loan months due on or before it). ``rates``: CHF
    per unit of the currency, by month (YYYY-MM); months without a rate take the last one."""
    years: dict[int, dict[str, Decimal]] = {}

    def entry(year: int) -> dict[str, Decimal]:
        return years.setdefault(year, dict.fromkeys(_FIELDS, Decimal(0)))

    for row in loan_rows:
        if row.due_date > until:
            continue
        rate = rate_on(rates, f"{row.due_date:%Y-%m}")
        if rate is None:
            raise ValueError(f"no exchange rate for {row.due_date:%Y-%m}")
        e = entry(row.due_date.year)
        cost = row.interest + row.insurance
        e["months"] += 1
        e["rate"] += rate
        e["cost"] += cost
        e["cost_chf"] += cost * rate
        e["principal"] += row.principal
        e["principal_chf"] += row.principal * rate
        e["reference"] += (cost + row.principal) * reference
    for receipt in receipts:
        if receipt.day > until:
            continue
        e = entry(receipt.day.year)
        e["payments"] += 1
        e["distributions"] += receipt.amount
        e["distributions_chf"] += receipt.chf
        e["reference"] -= receipt.amount * reference
    return [
        CarryYear(
            year,
            int(e["months"]),
            e["rate"] / e["months"] if e["months"] else Decimal(0),
            e["distributions"],
            e["distributions_chf"],
            int(e["payments"]),
            e["cost"],
            e["cost_chf"],
            e["principal"],
            e["principal_chf"],
            e["reference"],
        )
        for year, e in sorted(years.items())
    ]


_FIELDS = (
    "months",
    "rate",
    "distributions",
    "distributions_chf",
    "payments",
    "cost",
    "cost_chf",
    "principal",
    "principal_chf",
    "reference",
)


@dataclass(frozen=True)
class BalanceEffect:
    """Since the reference rate: what today's rate changed in CHF."""

    loan: Decimal  # negative: the loan is smaller in CHF
    value: Decimal  # negative: the holding is worth less in CHF
    equity: Decimal  # value - loan: positive when the change helped


def balance_effect(
    value: Decimal, loan: Decimal, rate: Decimal, reference: Decimal
) -> BalanceEffect:
    move = rate - reference
    return BalanceEffect(loan * move, value * move, (value - loan) * move)
