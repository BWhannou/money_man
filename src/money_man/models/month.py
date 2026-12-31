"""A calendar month: the one place for month arithmetic and the YYYY-MM text.

Months are stored and shown as "YYYY-MM" (the database, settings, the screens). Code that
computes with them uses ``Month``: adding months, the months between two dates, a day in
the month, the first and last day. ``str(month)`` gives the text back.
"""

import calendar
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from typing import overload

_TEXT = re.compile(r"(\d{4})-(0[1-9]|1[0-2])")


@dataclass(frozen=True, order=True)
class Month:
    year: int
    number: int  # 1 to 12

    def __post_init__(self) -> None:
        if not 1 <= self.number <= 12:
            raise ValueError(f"month number {self.number} is not 1 to 12")

    # --- Making one ----------------------------------------------------------------------

    @classmethod
    def parse(cls, text: str) -> "Month":
        """From "YYYY-MM"; ValueError for anything else."""
        found = _TEXT.fullmatch(text.strip()) if isinstance(text, str) else None
        if found is None:
            raise ValueError(f"{text!r} is not a month (use YYYY-MM).")
        return cls(int(found[1]), int(found[2]))

    @classmethod
    def of(cls, day: date) -> "Month":
        return cls(day.year, day.month)

    @classmethod
    def from_index(cls, index: int) -> "Month":
        return cls(index // 12, index % 12 + 1)

    # --- Arithmetic ------------------------------------------------------------------------

    @property
    def index(self) -> int:
        """Months since year 0: differences of indexes count months."""
        return self.year * 12 + self.number - 1

    def __add__(self, months: int) -> "Month":
        if not isinstance(months, int):
            return NotImplemented
        return Month.from_index(self.index + months)

    @overload
    def __sub__(self, other: int) -> "Month": ...

    @overload
    def __sub__(self, other: "Month") -> int: ...

    def __sub__(self, other):
        """A month minus months is a month; a month minus a month is the months between."""
        if isinstance(other, Month):
            return self.index - other.index
        if isinstance(other, int):
            return Month.from_index(self.index - other)
        return NotImplemented

    def until(self, last: "Month") -> Iterator["Month"]:
        """This month to ``last``, both included (nothing when ``last`` is before)."""
        for index in range(self.index, last.index + 1):
            yield Month.from_index(index)

    # --- Days ------------------------------------------------------------------------------

    @property
    def days(self) -> int:
        return calendar.monthrange(self.year, self.number)[1]

    @property
    def first_day(self) -> date:
        return date(self.year, self.number, 1)

    @property
    def last_day(self) -> date:
        return date(self.year, self.number, self.days)

    def day(self, day_of_month: int) -> date:
        """That day of the month; past the month's end, its last day (31 in February: 28)."""
        return date(self.year, self.number, min(max(day_of_month, 1), self.days))

    def __contains__(self, day: object) -> bool:
        return isinstance(day, date) and (day.year, day.month) == (self.year, self.number)

    # --- Text ------------------------------------------------------------------------------

    def __str__(self) -> str:
        return f"{self.year:04d}-{self.number:02d}"


def month_text(day: date) -> str:
    """The "YYYY-MM" of a date."""
    return str(Month.of(day))
