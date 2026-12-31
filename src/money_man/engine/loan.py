"""Amortizing loan with an initial deferral period (the workbook's "Amortization" sheet).

During the deferral months nothing is paid: each month's interest on the amount borrowed is set
aside and owed, but bears no interest itself (as in the bank's schedule, "intérêts différés").
From the next month a constant payment covers, in this order, the month's interest on the
capital, the interest set aside, then the capital:

    monthly rate  r = annual rate / 12
    interest      = capital still owed x r;  principal = payment - interest
    payment       = the constant amount that brings both to zero in the last month; without a
                    deferral, B x r / (1 - (1 + r)^-n)

The balance is the capital plus the interest set aside; "principal" is what reduces it.

Loan insurance is billed every month, deferral included, and does not reduce the balance.
Amounts are in the loan's currency (EUR for the SCPI financing); conversion to CHF is the
caller's job. Exact decimals are kept; rounding is for display only.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from ..models.month import Month


@dataclass(frozen=True)
class LoanTerms:
    principal: Decimal
    annual_rate: Decimal  # 0.024 = 2.4 %
    term_months: int  # deferral included
    deferral_months: int
    start_date: date  # due date of month 1
    monthly_insurance: Decimal = Decimal(0)

    def __post_init__(self) -> None:
        if self.principal <= 0:
            raise ValueError("the loan amount must be positive")
        if self.annual_rate < 0:
            raise ValueError("the interest rate cannot be negative")
        if not 0 <= self.deferral_months < self.term_months:
            raise ValueError("the deferral must be shorter than the term")
        if self.monthly_insurance < 0:
            raise ValueError("the insurance cannot be negative")

    @property
    def monthly_rate(self) -> Decimal:
        return self.annual_rate / 12

    @property
    def amortizing_months(self) -> int:
        return self.term_months - self.deferral_months


@dataclass(frozen=True)
class LoanMonth:
    number: int  # 1-based
    due_date: date
    opening: Decimal
    payment: Decimal  # principal and interest paid this month (0 while deferred)
    interest: Decimal
    principal: Decimal
    insurance: Decimal
    closing: Decimal
    deferred: bool

    @property
    def total_paid(self) -> Decimal:
        return self.payment + self.insurance


def add_months(day: date, months: int) -> date:
    """Excel EDATE: same day of month, clipped to the month's last day."""
    return (Month.of(day) + months).day(day.day)


def annuity(balance: Decimal, rate: Decimal, months: int) -> Decimal:
    if months <= 0:
        return balance
    if rate == 0:
        return balance / months
    return balance * rate / (1 - (1 + rate) ** -months)


def constant_payment(capital: Decimal, set_aside: Decimal, rate: Decimal, months: int) -> Decimal:
    """The payment that repays ``capital`` (bearing interest) and, before it, ``set_aside``
    (bearing none) in ``months``. During the first ``k`` months it pays the interest on the
    whole capital and clears ``set_aside``; an ordinary annuity repays what is left."""
    if set_aside == 0 or rate == 0:
        return annuity(capital + set_aside, rate, months)
    interest = capital * rate
    for k in range(1, months):
        factor = annuity(Decimal(1), rate, months - k)
        payment = factor * (capital + set_aside + k * interest) / (1 + factor * k)
        if k * (payment - interest) >= set_aside:
            return payment
    return interest + set_aside / months + capital / months  # one month only


def schedule(terms: LoanTerms) -> list[LoanMonth]:
    rate = terms.monthly_rate
    balance = terms.principal
    set_aside = Decimal(0)  # interest of the deferral, not paid yet; part of the balance
    rows: list[LoanMonth] = []
    payment = Decimal(0)
    for number in range(1, terms.term_months + 1):
        deferred = number <= terms.deferral_months
        if number == terms.deferral_months + 1:
            payment = constant_payment(terms.principal, set_aside, rate, terms.amortizing_months)
        interest = (balance - set_aside) * rate
        if deferred:
            principal, paid, closing = Decimal(0), Decimal(0), balance + interest
            set_aside += interest
        else:
            principal = payment - interest
            paid = payment
            if number == terms.term_months:  # absorb the last fraction of a centime
                principal, paid = balance, balance + interest
            closing = balance - principal
            set_aside = max(set_aside - principal, Decimal(0))
        rows.append(
            LoanMonth(
                number=number,
                due_date=add_months(terms.start_date, number - 1),
                opening=balance,
                payment=paid,
                interest=interest,
                principal=principal,
                insurance=terms.monthly_insurance,
                closing=closing,
                deferred=deferred,
            )
        )
        balance = closing
    return rows


@dataclass(frozen=True)
class LoanStatus:
    """The loan on a given day: the current month is the one whose due date falls in the same
    calendar month (as the workbook does); earlier months are paid."""

    on: date
    balance: Decimal  # opening balance of the current month
    current_month: int | None  # None before the first or after the last month
    months_paid: int
    monthly_payment: Decimal  # principal and interest, once amortizing
    capitalized_interest: Decimal
    interest_paid: Decimal  # cash interest of the months paid
    principal_repaid: Decimal  # principal of the months paid, net of the capitalized interest
    insurance_paid: Decimal
    remaining_interest: Decimal  # from the current month to the end
    remaining_insurance: Decimal
    total_interest: Decimal
    total_insurance: Decimal
    payoff_date: date
    principal: Decimal


def status(terms: LoanTerms, on: date, rows: list[LoanMonth] | None = None) -> LoanStatus:
    rows = rows if rows is not None else schedule(terms)
    key = (on.year, on.month)
    paid = [r for r in rows if (r.due_date.year, r.due_date.month) < key]
    rest = rows[len(paid) :]
    current = (
        rest[0].number if rest and (rest[0].due_date.year, rest[0].due_date.month) == key else None
    )
    if not paid:
        balance = terms.principal
    else:
        balance = paid[-1].closing
    capitalized = sum((r.interest for r in rows if r.deferred), Decimal(0))
    amortizing = next((r.payment for r in rows if not r.deferred), Decimal(0))
    return LoanStatus(
        on=on,
        balance=balance if rest else Decimal(0),
        current_month=current,
        months_paid=len(paid),
        monthly_payment=amortizing,
        capitalized_interest=capitalized,
        interest_paid=sum((r.interest for r in paid if not r.deferred), Decimal(0)),
        principal_repaid=sum((r.principal for r in paid), Decimal(0)),
        insurance_paid=sum((r.insurance for r in paid), Decimal(0)),
        remaining_interest=sum((r.interest for r in rest if not r.deferred), Decimal(0)),
        remaining_insurance=sum((r.insurance for r in rest), Decimal(0)),
        total_interest=sum((r.interest for r in rows), Decimal(0)),
        total_insurance=sum((r.insurance for r in rows), Decimal(0)),
        payoff_date=rows[-1].due_date,
        principal=terms.principal,
    )


def yearly(rows: list[LoanMonth]) -> list[tuple[int, Decimal, Decimal, Decimal, Decimal]]:
    """Per calendar year: (year, interest, principal repaid, insurance, closing balance).
    Capitalized interest counts as interest; its principal is 0 in deferred months."""
    years: dict[int, list[Decimal]] = {}
    for r in rows:
        entry = years.setdefault(r.due_date.year, [Decimal(0), Decimal(0), Decimal(0), r.closing])
        entry[0] += r.interest
        entry[1] += r.principal
        entry[2] += r.insurance
        entry[3] = r.closing
    return [(y, *values) for y, values in sorted(years.items())]  # type: ignore[misc]
