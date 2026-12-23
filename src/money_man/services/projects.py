"""The Finance screen's Projects section: each project with its payments and what it changes
(docs/finance.md). A project being considered is computed as if decided, and counts nowhere."""

from dataclasses import dataclass, replace
from datetime import date

from ..data.repository import Repository
from ..engine.cash_projection import PlannedFlow
from ..engine.forecast import ForecastInputs, forecast, rate_for
from ..engine.freedom import FreedomResult, freedom
from ..engine.projects import (
    DECIDED,
    DROPPED,
    HOME,
    HomePlan,
    Payment,
    Project,
    Source,
    home_effect,
    own_money,
)
from ..models.month import Month
from .cash_flow import pension_account_id
from .cash_projection import cash_projection, projection_account
from .forecast import forecast_inputs
from .freedom import freedom_view, load_settings


@dataclass(frozen=True)
class SpendingEffect:
    year: int
    net_worth: tuple[int, int] | None  # at its end, Baseline: without, with
    lowest_cash: tuple[int, int] | None  # over the next 12 months: without, with


@dataclass(frozen=True)
class HomeEffect:
    year: int
    sources: tuple[Source, ...]
    missing_minor: int
    net_worth: tuple[int, int] | None  # None: no mortgage rate typed, or money missing
    monthly: tuple[int, int] | None  # the rent, the home
    freedom: tuple[FreedomResult, FreedomResult] | None


@dataclass(frozen=True)
class ProjectView:
    project: Project
    payments: tuple[Payment, ...]
    today: date
    spending: SpendingEffect | None = None
    home: HomeEffect | None = None

    @property
    def total_minor(self) -> int:
        return sum(p.amount_minor for p in self.payments)

    @property
    def paid_minor(self) -> int:
        return sum(p.amount_minor for p in self.payments if p.paid)

    @property
    def to_confirm(self) -> tuple[Payment, ...]:
        return tuple(p for p in self.payments if p.to_confirm(self.today))

    @property
    def next(self) -> Payment | None:
        return next((p for p in self.payments if not p.paid and p.day >= self.today), None)


def payments_to_confirm(
    repository: Repository, today: date | None = None
) -> list[tuple[Project, Payment]]:
    """The decided projects' payments whose date has passed without a tick."""
    today = today or date.today()
    return [
        (project, p)
        for project in repository.projects()
        if project.status == DECIDED
        for p in repository.project_payments(project.id)
        if p.to_confirm(today)
    ]


def own_money_accounts(repository: Repository) -> list[tuple[str, str]]:
    """The accounts a home could be paid from, in the order they are used: the free ones, the
    pillar 3a, then the pension fund; the property already owned is left out."""
    inputs = forecast_inputs(repository)
    if inputs is None:
        return []
    held = {h.account_id for h in repository.real_estate_holdings()}
    order = {"pension_3a": 1, "pension_2": 2}
    found = [a for a in inputs.accounts if a.is_asset and a.id not in held and a.opening_minor > 0]
    found.sort(key=lambda a: (order.get(a.method, 0), -a.opening_minor))
    return [(a.id, a.name) for a in found]


def yearly_rent(repository: Repository) -> int:
    """The next 12 months' housing of the fixed costs, to start the form with."""
    month = Month.of(date.today())
    return sum(
        c.amount_minor
        for c in repository.fixed_costs()
        if c.category == "Housing"
        for i in range(12)
        if c.due(month + i)
    )


def _spending(
    repository: Repository, project: Project, inputs: ForecastInputs | None, today: date, year: int
) -> SpendingEffect:
    with_it = repository.planned_flows(considered=project.id)
    without = [f for f in with_it if f.project_id != project.id]
    worth = None
    if inputs is not None:
        start, base = inputs.start, repository.forecast_assumptions()

        def end(flows: list[PlannedFlow]) -> int | None:
            planned = [(f.flow_date, f.signed_minor) for f in flows if f.flow_date > start]
            return forecast(replace(inputs, planned=planned), base).year_end(year)

        before, after = end(without), end(with_it)
        if before is not None and after is not None:
            worth = (before, after)
    lowest = None
    account_id = projection_account(repository)
    if account_id:
        both = [
            cash_projection(repository, account_id, today, flows) for flows in (without, with_it)
        ]
        if both[0] is not None and both[1] is not None:
            lowest = (both[0].lowest[1], both[1].lowest[1])
    return SpendingEffect(year, worth, lowest)


def _home(
    repository: Repository, plan: HomePlan, inputs: ForecastInputs, today: date, target: int
) -> HomeEffect:
    base = repository.forecast_assumptions()
    states = {a.id: a for a in inputs.accounts}
    pension = pension_account_id(repository)
    chosen = [states[i] for i in plan.accounts if i in states]
    sources, missing = own_money(
        plan, [(a.id, a.name, a.opening_minor, rate_for(a, base), a.id == pension) for a in chosen]
    )
    year = max(target, plan.year)
    change = home_effect(plan, sources, year)
    worth = monthly = None
    if change is not None and not missing:
        before = forecast(inputs, base).year_end(year)
        worth = None if before is None else (before, before + change)
    if plan.mortgage_rate is not None:
        monthly = (round(plan.rent_minor / 12), round(plan.yearly_cost(plan.mortgage_rate) / 12))
    view = freedom_view(repository, today)
    both = None
    if view is not None and not missing:
        now = view.baseline
        used = {s.account_id: s.used_minor for s in sources}
        holdings = [
            replace(h, value_minor=h.value_minor - used.get(h.id, 0)) for h in now.inputs.holdings
        ]
        both = (now, freedom(replace(now.inputs, holdings=holdings), now.name))
    return HomeEffect(year, tuple(sources), missing, worth, monthly, both)


def project_views(repository: Repository, today: date | None = None) -> list[ProjectView]:
    today = today or date.today()
    projects = repository.projects()
    if not projects:
        return []
    inputs = forecast_inputs(repository, today)
    target = load_settings(repository).target(today).year
    found = []
    for project in projects:
        payments = tuple(repository.project_payments(project.id))
        spending = home = None
        if project.kind == HOME:
            if project.home is not None and inputs is not None and project.status != DROPPED:
                home = _home(repository, project.home, inputs, today, target)
        elif payments and project.status != DROPPED:
            spending = _spending(repository, project, inputs, today, target)
        found.append(ProjectView(project, payments, today, spending, home))
    order = {DECIDED: 0, DROPPED: 2}
    return sorted(found, key=lambda v: order.get(v.project.status, 1))
