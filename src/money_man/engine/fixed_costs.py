"""Fixed costs paid outside the credit card: rent, phone and internet, subscriptions, and
income tax under ordinary taxation. Each is entered once, with how often it is paid, and
the cash flow statement applies it to every month it falls due."""

from dataclasses import dataclass

SPENDING = "spending"
TAX = "tax"  # income tax paid outside the payslip (ordinary taxation)
KINDS = {SPENDING: "Spending", TAX: "Income tax"}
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
    kind: str  # SPENDING or TAX
    amount_minor: int  # paid each time it falls due
    frequency: str  # monthly, quarterly or yearly
    start_month: str  # YYYY-MM, the first payment
    end_month: str | None = None  # YYYY-MM, the last month it may fall due

    def due(self, month: str) -> bool:
        """Paid in ``month``: from the start month, every 1, 3 or 12 months, until the end."""
        if month < self.start_month or (self.end_month and month > self.end_month):
            return False
        step = FREQUENCIES[self.frequency]
        return (month_index(month) - month_index(self.start_month)) % step == 0

    @property
    def monthly_minor(self) -> int:
        """The cost spread over a month, for comparison."""
        return round(self.amount_minor / FREQUENCIES[self.frequency])
