"""The stress test of the Financial Freedom date (docs/finance.md, ROADMAP Phase 6b): each
assumption moved alone, the value from which the target year is missed, and several moved
together. Nothing here is stored, and nothing says how likely a case is."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date

from .freedom import FreedomInputs, FreedomResult, freedom

# Recomputes what follows from the assumptions (the budget's money in), else nothing.
Rebuild = Callable[[FreedomInputs], FreedomInputs]
RATE, MONEY, SHARE, SWITCH = "rate", "money", "share", "switch"
STEPS = 24  # halvings: far below what is shown


def same(inputs: FreedomInputs) -> FreedomInputs:
    return inputs


@dataclass(frozen=True)
class Stress:
    key: str
    name: str
    kind: str
    today: float  # the assumption (a shift or a share: 0 or 1)
    stressed: float
    worst: float  # where the search for the break-even stops


@dataclass(frozen=True)
class StressRow:
    stress: Stress
    reached: date | None
    gap_minor: int  # at the target date
    breaks_at: float | None  # the target is missed from there; None: not even at ``worst``


def with_value(inputs: FreedomInputs, key: str, value: float) -> FreedomInputs:
    """The inputs with one assumption at ``value``."""
    if key == "inflation":
        return replace(inputs, inflation=value)
    if key == "returns":  # a shift of every account's return
        return replace(inputs, holdings=[replace(h, rate=h.rate + value) for h in inputs.holdings])
    if key == "withdrawal":
        return replace(inputs, withdrawal_rate=value)
    if key == "spending":
        return replace(inputs, spending_minor=round(value))
    if key == "salary":
        return replace(inputs, salary_growth=value)
    if key == "contributions":
        return replace(inputs, count_mandatory=bool(value))
    if key == "avs":
        return replace(inputs, pension_minor=round(value))
    if key == "values":
        return replace(
            inputs,
            holdings=[
                replace(h, value_minor=round(h.value_minor * value)) for h in inputs.holdings
            ],
        )
    raise ValueError(key)


def stresses(inputs: FreedomInputs) -> list[Stress]:
    """What is moved, and by how much, from the most to the least fragile as first measured."""
    rate, spending, avs = inputs.withdrawal_rate, inputs.spending_minor, inputs.pension_minor
    growth = inputs.salary_growth
    found = [
        Stress("inflation", "Inflation", RATE, inputs.inflation, inputs.inflation + 0.01, 0.15),
        Stress("returns", "Returns, all accounts", SHARE, 0.0, -0.01, -0.15),
        Stress("withdrawal", "Withdrawal rate", RATE, rate, max(rate - 0.005, 0.005), 0.001),
        Stress("spending", "Spending in retirement", MONEY, spending, spending * 1.2, spending * 5),
        Stress("salary", "Salary growth", RATE, growth, growth - 0.02, -0.30),
    ]
    if inputs.count_mandatory and any(h.mandatory_minor > 0 for h in inputs.holdings):
        found.append(Stress("contributions", "Pension contributions", SWITCH, 1.0, 0.0, 0.0))
    if avs:
        found.append(Stress("avs", "AVS a year", MONEY, avs, avs * 0.8, 0.0))
    found.append(Stress("values", "Account values today", SHARE, 1.0, 0.7, 0.0))
    return found


def _missed(inputs: FreedomInputs, stress: Stress, value: float, rebuild: Rebuild) -> bool:
    return freedom(rebuild(with_value(inputs, stress.key, value))).gap_minor < 0


def breaks_at(inputs: FreedomInputs, stress: Stress, rebuild: Rebuild = same) -> float | None:
    """The first value, from today's towards ``worst``, that misses the target date."""
    if _missed(inputs, stress, stress.today, rebuild):
        return stress.today
    if not _missed(inputs, stress, stress.worst, rebuild):
        return None
    if stress.kind == SWITCH:
        return stress.worst
    good, bad = stress.today, stress.worst
    for _ in range(STEPS):
        middle = (good + bad) / 2
        if _missed(inputs, stress, middle, rebuild):
            bad = middle
        else:
            good = middle
    return bad


def stress_rows(inputs: FreedomInputs, rebuild: Rebuild = same) -> list[StressRow]:
    rows = []
    for stress in stresses(inputs):
        result = freedom(rebuild(with_value(inputs, stress.key, stress.stressed)))
        rows.append(
            StressRow(stress, result.reached, result.gap_minor, breaks_at(inputs, stress, rebuild))
        )
    return rows


def together(
    inputs: FreedomInputs, values: dict[str, float], rebuild: Rebuild = same
) -> FreedomResult:
    """Several assumptions at once."""
    for key, value in values.items():
        inputs = with_value(inputs, key, value)
    return freedom(rebuild(inputs))
