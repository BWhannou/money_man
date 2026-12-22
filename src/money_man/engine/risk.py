"""The Finance screen's risks (docs/finance.md, "Risk"): stress cases on the whole net worth,
the currencies, and how long the money lasts without a salary."""

from collections.abc import Sequence
from dataclasses import dataclass

from .employer_risk import Series, StressCase, window_returns

FX_MOVE = -0.10  # the fall shown for a currency


@dataclass(frozen=True)
class RiskCase:
    name: str
    employer_minor: int  # shares, matches and bonus
    stocks_minor: int  # the other stocks
    pay_minor: int

    @property
    def total_minor(self) -> int:
        return self.employer_minor + self.stocks_minor + self.pay_minor


def worst_window(series: Series) -> tuple[str, float] | None:
    """The worst 12 months of a series: (last month, return)."""
    windows = window_returns(series)
    return min(windows, key=lambda w: w[1]) if windows else None


def risk_cases(
    cases: Sequence[StressCase], stocks_minor: int, worst: tuple[str, float] | None
) -> list[RiskCase]:
    """The employer's cases, and after the crash one, the same crash with every other stock
    at its worst 12 months: they fell together."""
    found: list[RiskCase] = []
    for case in cases:
        employer = case.shares_minor + case.contingent_minor
        found.append(
            RiskCase(f"{case.name}, UBS -{case.fall * 100:.0f} %", employer, 0, case.income_minor)
        )
    crash = next((i for i, c in enumerate(cases) if c.bonus_lost and not c.job_lost), None)
    if crash is not None and worst is not None and worst[1] < 0 and stocks_minor > 0:
        month, fall = worst
        found.insert(
            crash + 1,
            RiskCase(
                f"{month[:4]} everywhere, other stocks {fall * 100:.0f} %",
                found[crash].employer_minor,
                round(stocks_minor * fall),
                found[crash].pay_minor,
            ),
        )
    return found


@dataclass(frozen=True)
class CurrencyLine:
    name: str
    amount_minor: int  # owned (+) or owed (-), in CHF

    @property
    def fall_minor(self) -> int:
        """What a fall of the currency by ``FX_MOVE`` changes."""
        return round(self.amount_minor * FX_MOVE)


@dataclass(frozen=True)
class Cover:
    name: str
    amount_minor: int
    months: float | None


def cover(name: str, amount_minor: int, outflows_minor: int | None) -> Cover:
    months = max(amount_minor, 0) / outflows_minor if outflows_minor else None
    return Cover(name, amount_minor, months)
