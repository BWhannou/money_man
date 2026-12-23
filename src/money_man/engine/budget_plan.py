"""The year's spending budget and where it stands (Phase 5d slice 3, docs/finance.md).

Three kinds of line: *fixed* (the fixed costs and the SCPI loan's interest and insurance),
*adjustable* (the card's categories and the trips) and *one-off* (planned payments). Fixed
and one-off lines fall in their own months; an adjustable one is spread evenly.
"""

from collections.abc import Sequence
from dataclasses import dataclass

FIXED, ADJUSTABLE, ONE_OFF = "fixed", "adjustable", "one_off"
OVER_SHARE = 0.10  # over the budget to date by more than this...
OVER_MINOR = 200_00  # ...and by at least this: worth an action


@dataclass(frozen=True)
class BudgetLine:
    key: str
    name: str
    kind: str
    base_minor: int | None  # the 12 months the budget starts from
    budget_minor: int  # the year
    typed: bool = False  # the user's amount, not the default
    months_known: int = 0  # complete months of the year, from January
    to_date_minor: int = 0  # the budget of those months
    spent_minor: int = 0  # over those months
    watched: bool = True  # an overrun of this line is worth an action (not the trips)

    @property
    def over_minor(self) -> int:
        """Spent above (+) or below (-) the budget to date."""
        return self.spent_minor - self.to_date_minor

    @property
    def left_minor(self) -> int:
        return self.budget_minor - self.spent_minor

    @property
    def landing_minor(self) -> int:
        """The year if the remaining months are spent as budgeted."""
        return self.spent_minor + self.budget_minor - self.to_date_minor

    @property
    def is_over(self) -> bool:
        return (
            self.kind == ADJUSTABLE
            and self.watched
            and self.months_known > 0
            and self.over_minor >= OVER_MINOR
            and self.over_minor > OVER_SHARE * self.to_date_minor
        )


def default_budget(base_minor: int, inflation: float) -> int:
    """The base raised by the inflation; a net refund is no budget."""
    return max(0, round(base_minor * (1 + inflation)))


def even_share(budget_minor: int, months: int) -> int:
    return round(budget_minor * months / 12)


def in_months(by_month: Sequence[int], months: int) -> int:
    """A fixed or one-off line's budget of the first ``months`` months."""
    return sum(by_month[:months])


@dataclass(frozen=True)
class Leaves:
    """What the budget leaves of the expected income, against the year's net worth goal."""

    income_minor: int  # after tax, with the employer's money
    spending_minor: int  # the landing (the budget while no month is complete)
    goal_minor: int | None  # the net worth increase wanted this year

    @property
    def left_minor(self) -> int:
        return self.income_minor - self.spending_minor

    @property
    def markets_minor(self) -> int | None:
        """The part of the goal the investments' returns must bring (0: none needed)."""
        return None if self.goal_minor is None else max(0, self.goal_minor - self.left_minor)
