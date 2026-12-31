"""Big projects (ROADMAP Phase 5d slice 8, docs/finance.md): a project's payments and what
can be changed in them at once, and a home purchase: the money needed, the banks' test and
what it costs. Pure: amounts in centimes, rates as fractions."""

import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date

from .cash_projection import add_months

SPENDING, HOME = "spending", "home"
CONSIDERING, DECIDED, DROPPED = "considering", "decided", "dropped"
TRANSFER, CARD = "transfer", "card"  # card: a line of a card or of Revolut
HARD_SHARE = 0.10  # of the price, at least, not from the pension fund (banks' own rules)
AMORTIZED_TO = 2 / 3  # of the price
AMORTIZING_YEARS = 15


@dataclass(frozen=True)
class Payment:
    id: str  # empty: not stored yet
    day: date
    amount_minor: int
    note: str = ""
    paid: bool = False
    method: str = ""  # how it was paid: TRANSFER, CARD, or not said
    line_id: str | None = None  # the card or Revolut line that took its place
    line_minor: int = 0
    line_text: str = ""

    @property
    def cost_minor(self) -> int:
        """The real amount once its line is linked, else the planned one."""
        return self.line_minor if self.line_id else self.amount_minor

    @property
    def waiting(self) -> bool:
        """Paid by card or Revolut, its line not linked yet."""
        return self.paid and self.method == CARD and not self.line_id

    def to_confirm(self, today: date) -> bool:
        """Its date has passed and it is not ticked."""
        return not self.paid and self.day < today


@dataclass(frozen=True)
class HomePlan:
    price_minor: int
    year: int  # of the purchase
    income_minor: int  # gross, a year
    accounts: tuple[str, ...] = ()  # the own money, taken in this order
    own_share: float = 0.20
    costs_share: float = 0.05  # notary, transfer tax, land register
    mortgage_rate: float | None = None  # expected; None: the effect is not computed
    rent_minor: int = 0  # a year of the rent it replaces
    growth: float = 0.0  # of the price, a year
    test_rate: float = 0.05
    upkeep: float = 0.01  # of the price, a year
    limit: float = 1 / 3  # of the income

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text: str) -> "HomePlan":
        data = json.loads(text)
        return cls(**{**data, "accounts": tuple(data["accounts"])})

    @property
    def costs_minor(self) -> int:
        return round(self.price_minor * self.costs_share)

    @property
    def needed_minor(self) -> int:
        return round(self.price_minor * self.own_share) + self.costs_minor

    @property
    def mortgage_minor(self) -> int:
        return self.price_minor - round(self.price_minor * self.own_share)

    @property
    def amortization_minor(self) -> int:
        """A year, down to two thirds of the price in 15 years."""
        above = self.mortgage_minor - self.price_minor * AMORTIZED_TO
        return round(max(0.0, above) / AMORTIZING_YEARS)

    def yearly_cost(self, rate: float) -> int:
        return (
            round(self.mortgage_minor * rate + self.price_minor * self.upkeep)
            + self.amortization_minor
        )

    @property
    def test_share(self) -> float | None:
        """The banks' test: the yearly cost at their rate, over the gross income."""
        return self.yearly_cost(self.test_rate) / self.income_minor if self.income_minor else None

    @property
    def largest_price_minor(self) -> int | None:
        """The price that just passes the test, with the same share of own money."""
        if not self.price_minor or not self.income_minor:
            return None
        cost = self.yearly_cost(self.test_rate) / self.price_minor
        return round(self.income_minor * self.limit / cost) if cost else None


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    kind: str
    status: str
    budget_minor: int | None = None
    home: HomePlan | None = None


@dataclass(frozen=True)
class Source:
    account_id: str
    name: str
    available_minor: int
    used_minor: int
    rate: float
    pension_fund: bool = False


def own_money(
    plan: HomePlan, accounts: Sequence[tuple[str, str, int, float, bool]]
) -> tuple[list[Source], int]:
    """The accounts used in order (id, name, value, rate, pension fund), and what is missing.
    The pension fund never brings the last 10 % of the price, nor the purchase costs."""
    left = plan.needed_minor
    pension_left = max(0, round(plan.price_minor * (plan.own_share - HARD_SHARE)))
    found = []
    for account_id, name, value, rate, pension in accounts:
        used = min(left, max(0, value), pension_left if pension else left)
        found.append(Source(account_id, name, value, used, rate, pension))
        left -= used
        if pension:
            pension_left -= used
    return found, left


def home_effect(plan: HomePlan, sources: Sequence[Source], last_year: int) -> int | None:
    """What the purchase changes in the net worth at the end of ``last_year``: the costs of
    buying, the growth the own money no longer earns, the home's own growth, and each year
    the rent saved less the interest and the upkeep. Paying the mortgage down changes
    nothing: it moves money. The interest is taken on the whole mortgage (a bit too much)."""
    if plan.mortgage_rate is None:
        return None
    years = max(0, last_year - plan.year)
    lost = sum(s.used_minor * ((1 + s.rate) ** years - 1) for s in sources)
    gained = plan.price_minor * ((1 + plan.growth) ** years - 1)
    kept = plan.rent_minor - (
        plan.mortgage_minor * plan.mortgage_rate + plan.price_minor * plan.upkeep
    )
    return round(-plan.costs_minor - lost + gained + years * kept)


# --- The payments --------------------------------------------------------------------------


def instalments(
    first: date, amount_minor: int, count: int, every_months: int = 1, note: str = ""
) -> list[Payment]:
    if amount_minor <= 0:
        raise ValueError("The amount must be above 0.")
    if not 1 <= count <= 120:
        raise ValueError("The number of payments must be between 1 and 120.")
    return [
        Payment("", add_months(first, i * every_months), amount_minor, note) for i in range(count)
    ]


def shift(payments: Sequence[Payment], months: int) -> list[Payment]:
    """The payments not made yet, moved by some months; those made keep their date."""
    return [p if p.paid else replace(p, day=add_months(p.day, months)) for p in payments]


def spread(
    payments: Sequence[Payment], count: int, total_minor: int | None = None
) -> list[Payment]:
    """What is left to pay (or ``total_minor``), in ``count`` equal monthly payments from the
    first one not made; the last takes the odd centimes."""
    left = sorted((p for p in payments if not p.paid), key=lambda p: p.day)
    total = sum(p.amount_minor for p in left) if total_minor is None else total_minor
    if not left:
        raise ValueError("Every payment is already made.")
    if not 1 <= count <= 120:
        raise ValueError("The number of payments must be between 1 and 120.")
    each = total // count
    if each <= 0:
        raise ValueError("The amount left must be above 0.")
    new = instalments(left[0].day, each, count)
    new[-1] = replace(new[-1], amount_minor=total - each * (count - 1))
    # The lines kept hold their id and note, so a change is an edit, not a new plan.
    new = [
        replace(p, id=left[i].id, note=left[i].note) if i < len(left) else p
        for i, p in enumerate(new)
    ]
    return [p for p in payments if p.paid] + new
