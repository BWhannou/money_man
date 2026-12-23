"""What each tab of the Finance screen shows, computed once for its Summary tab: the actions
and the summary read the same views."""

from dataclasses import dataclass
from datetime import date

from ..data.repository import Repository
from ..engine.projects import Payment, Project
from ..engine.real_estate import Operation
from .budget import BudgetView, budget_view
from .freedom import FreedomView, freedom_view
from .next_franc import financed
from .returns import ReturnsView, return_years, returns_view
from .risk import RiskView, risk_view
from .tax import TaxView, tax_view


@dataclass(frozen=True)
class FinanceViews:
    freedom: FreedomView | None
    budget: BudgetView | None
    returns: ReturnsView | None
    risk: RiskView | None
    tax: TaxView | None
    loan: Operation | None  # the holding with its loan
    projects: tuple[tuple[Project, tuple[Payment, ...]], ...]


def finance_views(repository: Repository, today: date | None = None) -> FinanceViews:
    today = today or date.today()
    years = return_years(repository)
    return FinanceViews(
        freedom_view(repository, today),
        budget_view(repository, today),
        returns_view(repository, years[-1]) if years else None,
        risk_view(repository),
        tax_view(repository),
        financed(repository, today),
        tuple((p, tuple(repository.project_payments(p.id))) for p in repository.projects()),
    )
