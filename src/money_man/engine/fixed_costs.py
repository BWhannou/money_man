"""Fixed costs paid outside the credit card: rent, insurance, phone and internet,
subscriptions, income tax under ordinary taxation, and fixed saving such as pillar 3a. Each
is entered once, with how often it is paid, and the cash flow statement applies it to every
month it falls due: spending by category, tax with the income, saving with the saved."""

import calendar
from dataclasses import dataclass
from datetime import date

SPENDING = "spending"
TAX = "tax"  # income tax paid outside the payslip (ordinary taxation)
SAVING = "saving"  # paid into savings, e.g. pillar 3a: saved, not spent
KINDS = {SPENDING: "Spending", TAX: "Income tax", SAVING: "Saving (e.g. pillar 3a)"}
CATEGORIES = (
    "Housing",
    "Health insurance",
    "Moto insurance",
    "Other insurance",
    "Telecom",
    "Subscriptions",
    "Transport",
)
FREQUENCIES = {"monthly": 1, "quarterly": 3, "yearly": 12}


def month_index(month: str) -> int:
    """YYYY-MM to a count of months, for arithmetic."""
    return int(month[:4]) * 12 + int(month[5:7]) - 1


def month_text(index: int) -> str:
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def previous_month(month: str) -> str:
    return month_text(month_index(month) - 1)


@dataclass(frozen=True)
class FixedCost:
    id: str
    name: str
    kind: str  # SPENDING, TAX or SAVING
    category: str | None  # one of CATEGORIES for spending, else None
    amount_minor: int  # paid each time it falls due
    frequency: str  # monthly, quarterly or yearly
    start_month: str  # YYYY-MM, the first payment
    end_month: str | None = None  # YYYY-MM, the last month it may fall due
    day_of_month: int = 1  # paid on this day; past the month's end, on its last day
    target_account_id: str | None = None  # saving: the account it is paid into

    def due(self, month: str) -> bool:
        """Paid in ``month``: from the start month, every 1, 3 or 12 months, until the end."""
        if month < self.start_month or (self.end_month and month > self.end_month):
            return False
        step = FREQUENCIES[self.frequency]
        return (month_index(month) - month_index(self.start_month)) % step == 0

    def pay_date(self, month: str) -> date:
        year, number = int(month[:4]), int(month[5:7])
        last = calendar.monthrange(year, number)[1]
        return date(year, number, min(self.day_of_month, last))

    @property
    def group(self) -> str:
        """Where the statement shows it: the category, or the kind for tax and saving."""
        return self.category or KINDS[self.kind]

    @property
    def monthly_minor(self) -> int:
        """The cost spread over a month, for comparison."""
        return round(self.amount_minor / FREQUENCIES[self.frequency])
