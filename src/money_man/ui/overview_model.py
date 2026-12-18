"""Everything the Overview screen shows, computed without any UI code (testable headless)."""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta

from ..data.repository import EntryRow
from ..engine.balance_sheet import (
    BalanceSheet,
    Change,
    balance_sheet,
    change_over,
    change_since_previous,
    net_worth_history,
)
from ..engine.year_on_year import YearChange, YearCheck, year_on_year
from ..models.account import AccountSide
from ..models.money import chart_value
from ..models.month import Month


@dataclass(frozen=True)
class ChartPoint:
    x: int  # days since the first snapshot, so spacing follows real time
    y: float  # CHF, for plotting only; displayed values come from the centimes
    snapshot_date: date
    net_worth_minor: int


@dataclass(frozen=True)
class Tick:
    value: float
    label: str


@dataclass(frozen=True)
class QuarterChange:
    """Net worth from the last snapshot of the previous quarter (or the first snapshot) to the
    last snapshot of this quarter."""

    year: int
    quarter: int
    start: date
    end: date
    start_minor: int
    end_minor: int
    complete: bool = True  # False: the latest quarter, whose last snapshot is before its end

    @property
    def label(self) -> str:
        return f"Q{self.quarter} {self.year}"

    @property
    def change_minor(self) -> int:
        return self.end_minor - self.start_minor

    @property
    def relative(self) -> float | None:
        """Change over the starting net worth; None when that is zero or negative."""
        if self.start_minor <= 0:
            return None
        return self.change_minor / self.start_minor

    @property
    def partial(self) -> bool:
        """Starts at the first snapshot, inside the quarter."""
        return (self.start.year, (self.start.month - 1) // 3 + 1) == (self.year, self.quarter)


def quarterly_changes(points: Sequence[ChartPoint]) -> list[QuarterChange]:
    def key(day: date) -> tuple[int, int]:
        return day.year, (day.month - 1) // 3 + 1

    last_of: dict[tuple[int, int], ChartPoint] = {}
    for point in points:
        last_of[key(point.snapshot_date)] = point
    changes = []
    previous = points[0] if points else None
    for quarter, end in sorted(last_of.items()):
        if previous is not None and end.snapshot_date > previous.snapshot_date:
            changes.append(
                QuarterChange(
                    quarter[0],
                    quarter[1],
                    previous.snapshot_date,
                    end.snapshot_date,
                    previous.net_worth_minor,
                    end.net_worth_minor,
                )
            )
        previous = end
    if changes:
        last = changes[-1]
        quarter_end = date(last.year + (last.quarter == 4), last.quarter * 3 % 12 + 1, 1)
        if last.end < quarter_end - timedelta(days=1):
            changes[-1] = replace(last, complete=False)
    return changes


def percent_ticks(low: float, high: float) -> tuple[Tick, ...]:
    """Axis ticks for ratios (0.05 = 5 %), always including zero."""
    low, high = min(low, 0.0), max(high, 0.0)
    step = nice_step(high - low or 0.01)
    start = math.floor(low / step) * step
    end = math.ceil(high / step) * step
    count = round((end - start) / step)
    return tuple(
        Tick(start + i * step, f"{(start + i * step) * 100:.{0 if step >= 0.01 else 1}f} %")
        for i in range(count + 1)
    )


@dataclass(frozen=True)
class OverviewModel:
    as_of: date
    net_worth_minor: int
    assets_minor: int
    liabilities_minor: int
    since_previous: Change | None
    over_year: Change | None
    points: tuple[ChartPoint, ...]
    y_ticks: tuple[Tick, ...]
    x_ticks: tuple[Tick, ...]
    sheet: BalanceSheet
    quarters: tuple[QuarterChange, ...] = ()
    year_changes: tuple[YearChange, ...] = ()  # one per balance sheet a year after another


def build_overview(
    rows: list[EntryRow],
    new_money: Callable[[list[Month]], int | None] | None = None,
    check: Callable[[date, date], YearCheck] | None = None,
) -> OverviewModel | None:
    """``new_money``: what was kept over some months (services.cash_flow.new_money), to split
    the year-on-year change; without it, only the totals. ``check``: the accounts' imported
    flows over a window (services.year_check), to check the split."""
    history = net_worth_history(rows)
    sheet = balance_sheet(rows)
    if not history or sheet is None:
        return None
    latest = history[-1]
    first = history[0].snapshot_date
    points = tuple(
        ChartPoint(
            (p.snapshot_date - first).days,
            chart_value(p.net_worth_minor),
            p.snapshot_date,
            p.net_worth_minor,
        )
        for p in history
    )
    return OverviewModel(
        as_of=latest.snapshot_date,
        net_worth_minor=latest.net_worth_minor,
        assets_minor=sheet.total_minor(AccountSide.ASSET),
        liabilities_minor=sheet.total_minor(AccountSide.LIABILITY),
        since_previous=change_since_previous(history),
        over_year=change_over(history, 365),
        points=points,
        y_ticks=value_ticks(min(p.y for p in points), max(p.y for p in points)),
        x_ticks=year_ticks(points[0].snapshot_date, points[-1].snapshot_date),
        sheet=sheet,
        quarters=tuple(quarterly_changes(points)),
        year_changes=tuple(
            year_on_year(
                history,
                new_money or (lambda months: None),
                check or (lambda start, end: YearCheck()),
            )
        ),
    )


def nice_step(span: float, target_ticks: int = 5) -> float:
    """A 1/2/2.5/5 x 10^n step that gives roughly ``target_ticks`` intervals."""
    if span <= 0:
        return 1.0
    raw = span / target_ticks
    magnitude = 10 ** math.floor(math.log10(raw))
    for factor in (1, 2, 2.5, 5, 10):
        if raw <= factor * magnitude:
            return factor * magnitude
    return 10 * magnitude


def value_ticks(low: float, high: float) -> tuple[Tick, ...]:
    """Axis ticks from a rounded value at or below ``low`` to one at or above ``high``.

    The axis starts at zero when all values are positive and zero is reasonably close, so the
    line is not exaggerated; otherwise it hugs the data.
    """
    if low > 0 and low < high * 0.5:
        low = 0.0
    step = nice_step(high - low)
    start = math.floor(low / step) * step
    end = math.ceil(high / step) * step
    count = round((end - start) / step)
    return tuple(Tick(start + i * step, compact_chf(start + i * step)) for i in range(count + 1))


def year_ticks(first: date, last: date) -> tuple[Tick, ...]:
    """One tick on 1 January of each year inside the range, in days since ``first``."""
    return tuple(
        Tick((date(year, 1, 1) - first).days, str(year))
        for year in range(first.year + 1, last.year + 1)
    )


def compact_chf(value: float) -> str:
    """Axis label: 250k, 1.2M, -50k."""
    magnitude = abs(value)
    if magnitude >= 1_000_000:
        text = f"{value / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    elif magnitude >= 1_000:
        text = f"{value / 1_000:.0f}k"
    else:
        text = f"{value:.0f}"
    return text


def format_chf(minor: int, signed: bool = False) -> str:
    """CHF 256'001.62 (Swiss thousands separator); ``signed`` adds + for gains."""
    sign = "-" if minor < 0 else ("+" if signed and minor > 0 else "")
    whole, cents = divmod(abs(minor), 100)
    return f"{sign}CHF {whole:,}.{cents:02d}".replace(",", "'")
