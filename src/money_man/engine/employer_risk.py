"""Employer-share risk (docs/employer_risk.md): what depends on the employer, stress cases,
the chance of a loss from the share's own history, and what a switch to a world index did.

Pure functions. Series are monthly: ``{"YYYY-MM": value}``, a total-return level (dividends
reinvested) or a price; amounts are CHF minor units.
"""

import random
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from ..models.month import Month

Series = Mapping[str, float]

BLOCK_MONTHS = 6  # months drawn together, so a crisis keeps its run of bad months
PATHS = 10_000
SEED = 1
CRASH = -0.5  # a "crash" window: the share lost more than half in 12 months
PERIODS = ((2003, 2007), (2008, 2012), (2013, 2019), (2020, 2100))  # by the window's end year


# --- Stress cases -----------------------------------------------------------------------------


@dataclass(frozen=True)
class JobLoss:
    rate: float = 0.70  # unemployment pay: share of the insured salary
    months: int = 18
    insured_cap_minor: int = 12_350_00  # CHF 148'200 a year


@dataclass(frozen=True)
class StressCase:
    name: str
    fall: float  # the price fall, 0.3 for -30 %
    bonus_lost: bool
    job_lost: bool
    shares_minor: int  # loss on the owned shares (negative)
    contingent_minor: int  # loss on the unvested matches and the bonus (negative)
    income_minor: int  # pay lost while unemployed, before tax (negative)

    @property
    def total_minor(self) -> int:
        return self.shares_minor + self.contingent_minor + self.income_minor


CASES = (
    ("Bad year", 0.30, False, False),
    ("2008-like", 0.70, True, False),
    ("Bank failure", 0.95, True, True),
)


def unemployment_pay(gross_monthly_minor: int, job: JobLoss) -> int:
    return round(job.rate * min(gross_monthly_minor, job.insured_cap_minor))


def stress_cases(
    owned_minor: int,
    unvested_net_minor: int,
    bonus_minor: int,
    gross_monthly_minor: int,
    job: JobLoss,
) -> list[StressCase]:
    """The three cases: the owned shares fall; the matches fall with them, or are lost with
    the job; the bonus is lost from the second case; the third adds unemployment."""
    cases: list[StressCase] = []
    for name, fall, bonus_lost, job_lost in CASES:
        matches = unvested_net_minor if job_lost else round(unvested_net_minor * fall)
        income = 0
        if job_lost:
            income = (gross_monthly_minor - unemployment_pay(gross_monthly_minor, job)) * job.months
        cases.append(
            StressCase(
                name,
                fall,
                bonus_lost,
                job_lost,
                -round(owned_minor * fall),
                -(matches + (bonus_minor if bonus_lost else 0)),
                -income,
            )
        )
    return cases


# --- From the history -------------------------------------------------------------------------


def months_of(*series: Series) -> list[str]:
    """The months every series has, in order."""
    common = set(series[0])
    for s in series[1:]:
        common &= set(s)
    return sorted(common)


def window_returns(series: Series, months: int = 12) -> list[tuple[str, float]]:
    """(end month, return) of every ``months``-long window."""
    keys = sorted(series)
    return [
        (keys[i + months], series[keys[i + months]] / series[keys[i]] - 1)
        for i in range(len(keys) - months)
    ]


def frequency_below(series: Series, fall: float, months: int = 12) -> float | None:
    """Share of the ``months``-long windows that lost more than ``fall``."""
    windows = [r for _, r in window_returns(series, months)]
    if not windows:
        return None
    return sum(1 for r in windows if r < -fall) / len(windows)


@dataclass(frozen=True)
class LossOdds:
    months: int
    below_20: float  # chance of losing more than 20 %
    below_50: float
    worst_1_in_20: float  # the 5th percentile return
    median: float


def loss_odds(
    series: Series,
    horizons: Sequence[int] = (12, 36),
    paths: int = PATHS,
    block: int = BLOCK_MONTHS,
    seed: int = SEED,
) -> list[LossOdds]:
    """Paths drawn from the series' own monthly returns, ``block`` months at a time (so the
    crashes keep their length); seeded, so the same history gives the same figures."""
    keys = sorted(series)
    monthly = [series[b] / series[a] for a, b in zip(keys, keys[1:], strict=False)]
    if len(monthly) <= block:
        return []
    draw = random.Random(seed)
    found: list[LossOdds] = []
    for horizon in horizons:
        ends: list[float] = []
        for _ in range(paths):
            value, done = 1.0, 0
            while done < horizon:
                start = draw.randrange(len(monthly) - block + 1)
                for factor in monthly[start : start + min(block, horizon - done)]:
                    value *= factor
                done += min(block, horizon - done)
            ends.append(value - 1)
        ends.sort()
        found.append(
            LossOdds(
                horizon,
                sum(1 for r in ends if r < -0.2) / paths,
                sum(1 for r in ends if r < -0.5) / paths,
                ends[paths // 20],
                statistics.median(ends),
            )
        )
    return found


def world_in_chf(index_usd: Series, usd_chf: Series, dividend: float) -> dict[str, float]:
    """A price index in USD as a total-return level in CHF: converted at each month's rate,
    plus ``dividend`` a year spread over the months."""
    keys = months_of(index_usd, usd_chf)
    level: dict[str, float] = {}
    value = 1.0
    for i, key in enumerate(keys):
        if i:
            before = keys[i - 1]
            value *= (index_usd[key] * usd_chf[key]) / (index_usd[before] * usd_chf[before])
            value *= (1 + dividend) ** (1 / 12)
        level[key] = value
    return level


def dividend_yield(total_return: Series, price_index: Series) -> float | None:
    """The yearly gap between a fund's total return and the price index it tracks: its
    dividends, less the fund's fees."""
    keys = months_of(total_return, price_index)
    if len(keys) < 25:
        return None
    first, last = keys[0], keys[-1]
    years = (len(keys) - 1) / 12
    fund = (total_return[last] / total_return[first]) ** (1 / years)
    index = (price_index[last] / price_index[first]) ** (1 / years)
    return fund / index - 1


@dataclass(frozen=True)
class Period:
    first_year: int
    last_year: int
    windows: int
    better: float  # share of windows where the switch was better
    median_gap: float


@dataclass(frozen=True)
class SwitchStats:
    """Selling the share for the index, 12 months later: the index's return less the
    share's, over every 12-month window both series have."""

    first: str  # the first window's end month
    last: str
    windows: int
    better: float  # share of windows where the switch was better
    median_better: float  # median gap of those windows
    median_worse: float  # median gap of the others (negative)
    worst_1_in_10: float  # the 10th percentile gap
    best_1_in_10: float
    median_gap: float
    crash_windows: int  # windows where the share lost more than half
    crash_share: float  # the share's median return in them
    crash_index: float
    crash_gap: float
    periods: tuple[Period, ...]


def switch_stats(share: Series, index: Series, months: int = 12) -> SwitchStats | None:
    keys = months_of(share, index)
    rows: list[tuple[str, float, float]] = []
    for i in range(len(keys) - months):
        a, b = keys[i], keys[i + months]
        rows.append((b, share[b] / share[a] - 1, index[b] / index[a] - 1))
    if len(rows) < 12:
        return None
    gaps = [w - s for _, s, w in rows]
    ranked = sorted(gaps)
    better = [g for g in gaps if g > 0]
    worse = [g for g in gaps if g < 0]
    crash = [(s, w) for _, s, w in rows if s < CRASH]
    periods: list[Period] = []
    for first_year, last_year in PERIODS:
        inside = [w - s for end, s, w in rows if first_year <= Month.parse(end).year <= last_year]
        if inside:
            periods.append(
                Period(
                    max(first_year, Month.parse(rows[0][0]).year),
                    min(last_year, Month.parse(rows[-1][0]).year),
                    len(inside),
                    sum(1 for g in inside if g > 0) / len(inside),
                    statistics.median(inside),
                )
            )
    n = len(gaps)
    return SwitchStats(
        rows[0][0],
        rows[-1][0],
        n,
        len(better) / n,
        statistics.median(better) if better else 0.0,
        statistics.median(worse) if worse else 0.0,
        ranked[n // 10],
        ranked[n * 9 // 10],
        statistics.median(gaps),
        len(crash),
        statistics.median(s for s, _ in crash) if crash else 0.0,
        statistics.median(w for _, w in crash) if crash else 0.0,
        statistics.median(w - s for s, w in crash) if crash else 0.0,
        tuple(periods),
    )
