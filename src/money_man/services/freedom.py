"""Financial Freedom from the user's data and settings (docs/finance.md).

The settings live in the database (``freedom.settings``), never in the repository: the
birth date in particular is personal.
"""

import json
from dataclasses import asdict, dataclass, field, replace
from datetime import date

from ..data.repository import Repository
from ..engine.cash_flow_statement import add, statement
from ..engine.forecast import BASELINE, OPTIMISTIC, PESSIMISTIC, rate_for, scenario
from ..engine.freedom import FreedomInputs, FreedomResult, Holding, freedom
from ..models.month import Month
from .cash_flow import cash_flow_months, month_inputs, pension_account_id
from .forecast import forecast_inputs
from .year_check import recorded_money_in

SETTINGS_KEY = "freedom.settings"
SCENARIOS = (PESSIMISTIC, BASELINE, OPTIMISTIC)
GROUPS = ("Retirement Accounts", "Family Accounts")
MANDATORY_SOURCES = ("payslips", "employer")  # the pension contributions of the payslip
ORDERS = "standing orders"
TARGET_YEARS = 7  # the default target: the end of the year 7 years from now


@dataclass(frozen=True)
class FreedomSettings:
    birth_date: date | None = None
    retirement_age: int = 65
    target_year: int | None = None  # None: 7 years from now
    spending_minor: int | None = None  # None: the last 12 months'
    avs_monthly_minor: int | None = None  # the AVS estimate (today's francs); None: none
    avs_13th: bool = False  # the 13th AVS pension, paid once a year since December 2026
    withdrawal_rate: float = 0.035
    count_mandatory: bool = True
    groups: tuple[str, ...] = field(default=GROUPS)

    def to_json(self) -> str:
        data = asdict(self)
        data["birth_date"] = self.birth_date.isoformat() if self.birth_date else None
        data["groups"] = list(self.groups)
        return json.dumps(data, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> "FreedomSettings":
        data = json.loads(text)
        born = data.get("birth_date")
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        known["birth_date"] = date.fromisoformat(born) if born else None
        known["groups"] = tuple(data.get("groups") or GROUPS)
        return replace(cls(), **known)

    def target(self, today: date) -> date:
        return date(self.target_year or today.year + TARGET_YEARS, 12, 31)

    def retirement(self) -> date | None:
        """The first AVS pension: the month after the birthday at the retirement age."""
        if self.birth_date is None:
            return None
        return (Month.of(self.birth_date) + (12 * self.retirement_age + 1)).first_day

    @property
    def avs_yearly_minor(self) -> int:
        return (self.avs_monthly_minor or 0) * (13 if self.avs_13th else 12)


def load_settings(repository: Repository) -> FreedomSettings:
    stored = repository.get_setting(SETTINGS_KEY)
    return FreedomSettings.from_json(stored) if stored else FreedomSettings()


def save_settings(repository: Repository, settings: FreedomSettings) -> None:
    if settings.withdrawal_rate <= 0:
        raise ValueError("The withdrawal rate must be above 0 %.")
    if not 50 <= settings.retirement_age <= 75:
        raise ValueError("The retirement age must be between 50 and 75.")
    repository.set_setting(SETTINGS_KEY, settings.to_json())


@dataclass(frozen=True)
class FreedomView:
    settings: FreedomSettings
    first_month: Month  # the 12 months the spending and the pace come from
    last_month: Month
    spending_default_minor: int
    holdings: tuple[tuple[str, str, int, int, int], ...]  # name, group, value, in, mandatory
    results: tuple[FreedomResult, ...]  # Pessimistic, Baseline, Optimistic

    @property
    def baseline(self) -> FreedomResult:
        return self.results[SCENARIOS.index(BASELINE)]


def last_twelve_months(today: date) -> tuple[Month, Month]:
    last = Month.of(today) - 1
    return last - 11, last


def spending_last_twelve(repository: Repository, today: date) -> int:
    first, last = last_twelve_months(today)
    months = [m for m in cash_flow_months(repository) if first <= m <= last]
    if not months:
        return 0
    return statement(add([month_inputs(repository, m) for m in months])).spending_minor


def money_in(repository: Repository, today: date) -> dict[str, tuple[int, int]]:
    """Per account: what went in over the last 12 complete months, and of it the mandatory
    pension contributions."""
    first, last = last_twelve_months(today)
    start, end = first.first_day, last.last_day
    pension = pension_account_id(repository)
    found: dict[str, tuple[int, int]] = {}
    for account_id, items in recorded_money_in(repository, start, end).items():
        total = mandatory = 0
        for day, amount, source in items:
            if start <= day <= end:
                total += amount
                if account_id == pension and source in MANDATORY_SOURCES:
                    mandatory += amount
        found[account_id] = (total, mandatory)
    return found


def standing_orders(repository: Repository, today: date) -> dict[str, int]:
    """Per account: what the standing orders paid in over the last 12 complete months."""
    first, last = last_twelve_months(today)
    start, end = first.first_day, last.last_day
    return {
        account_id: sum(a for day, a, s in items if s == ORDERS and start <= day <= end)
        for account_id, items in recorded_money_in(repository, start, end).items()
    }


def freedom_view(repository: Repository, today: date | None = None) -> FreedomView | None:
    """None without a birth date or a balance sheet."""
    today = today or date.today()
    settings = load_settings(repository)
    retirement = settings.retirement()
    start = forecast_inputs(repository, today)
    if retirement is None or start is None:
        return None
    groups = {a.id: a.group_name for a in repository.list_accounts()}
    counted = [
        a
        for a in start.accounts
        if a.is_asset and groups.get(a.id) in settings.groups and a.opening_minor
    ]
    flows = money_in(repository, today)
    default = spending_last_twelve(repository, today)
    spending = settings.spending_minor if settings.spending_minor is not None else default
    base = repository.forecast_assumptions()
    results = []
    for name in SCENARIOS:
        assumptions = scenario(base, name)
        holdings = [
            Holding(
                a.id,
                a.name,
                a.opening_minor,
                rate_for(a, assumptions),
                *flows.get(a.id, (0, 0)),
            )
            for a in counted
        ]
        inputs = FreedomInputs(
            today,
            settings.target(today),
            retirement,
            spending,
            settings.avs_yearly_minor,
            settings.withdrawal_rate,
            assumptions.spending_growth,
            assumptions.salary_growth,
            holdings,
            settings.count_mandatory,
        )
        results.append(freedom(inputs, name))
    first, last = last_twelve_months(today)
    return FreedomView(
        settings,
        first,
        last,
        default,
        tuple(
            (a.name, groups.get(a.id, ""), a.opening_minor, *flows.get(a.id, (0, 0)))
            for a in counted
        ),
        tuple(results),
    )
