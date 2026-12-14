"""Everything the Overview screen shows, computed without any UI code (testable headless)."""

import math
from dataclasses import dataclass
from datetime import date

from ..data.repository import EntryRow
from ..engine.balance_sheet import (
    BalanceSheet,
    Change,
    balance_sheet,
    change_over,
    change_since_previous,
    net_worth_history,
)
from ..models.account import AccountSide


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


def build_overview(rows: list[EntryRow]) -> OverviewModel | None:
    history = net_worth_history(rows)
    sheet = balance_sheet(rows)
    if not history or sheet is None:
        return None
    latest = history[-1]
    first = history[0].snapshot_date
    points = tuple(
        ChartPoint(
            (p.snapshot_date - first).days,
            p.net_worth_minor / 100,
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
