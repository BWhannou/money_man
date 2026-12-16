"""Forecast runs: the baseline forecast as made on each monthly update, kept to be compared
later with what happened (docs/goals.md, "Trusting the forecast").

A run is made from the latest balance sheet. While that balance sheet stays the latest, a
change to it remakes the run; once a newer one exists, the run is frozen, so later knowledge
(a payslip, a new fixed cost) never leaks into a past forecast.

Per month, in net-worth terms (transfers between own accounts cancel out):

    net worth(m) = net worth(m - 1) + income - spending + valuation change

``saved = income - spending`` is the part the forecast check calls saving; the valuation
change is the market part. Vesting matching shares count as income, as in the forecast.
"""

import json
from dataclasses import dataclass, replace
from datetime import date

from .forecast import Assumptions, ForecastInputs, ForecastResult, forecast

RUN_MONTHS = 24


@dataclass(frozen=True)
class RunMonth:
    month: str  # YYYY-MM, month-end values
    net_worth_minor: int
    income_minor: int
    spending_minor: int
    valuation_minor: int

    @property
    def saved_minor(self) -> int:
        return self.income_minor - self.spending_minor


@dataclass(frozen=True)
class ForecastRun:
    snapshot_date: date  # the balance sheet the forecast starts from
    made_on: date
    assumptions: Assumptions
    opening_net_worth_minor: int
    months: tuple[RunMonth, ...]

    def months_json(self) -> str:
        return json.dumps(
            {
                "opening_net_worth": self.opening_net_worth_minor,
                "months": [
                    [
                        m.month,
                        m.net_worth_minor,
                        m.income_minor,
                        m.spending_minor,
                        m.valuation_minor,
                    ]
                    for m in self.months
                ],
            }
        )

    @classmethod
    def from_stored(
        cls, snapshot_date: date, made_on: date, assumptions: str, months: str
    ) -> "ForecastRun":
        data = json.loads(months)
        return cls(
            snapshot_date,
            made_on,
            Assumptions.from_json(assumptions),
            int(data["opening_net_worth"]),
            tuple(RunMonth(m[0], *(int(x) for x in m[1:])) for m in data["months"]),
        )


def make_run(inputs: ForecastInputs, baseline: Assumptions, made_on: date) -> ForecastRun:
    """The baseline forecast from ``inputs`` over ``RUN_MONTHS`` months."""
    years = -(-RUN_MONTHS // 12)
    result: ForecastResult = forecast(inputs, replace(baseline, horizon_years=years))
    months = []
    for month, nw in list(zip(result.months, result.net_worth, strict=True))[:RUN_MONTHS]:
        totals = result.month_totals(month)
        months.append(RunMonth(month, nw, totals.income, totals.spending, totals.valuation))
    return ForecastRun(
        inputs.start, made_on, result.assumptions, result.opening_net_worth, tuple(months)
    )
