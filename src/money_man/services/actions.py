"""The open actions, gathered from each source (docs/finance.md)."""

from datetime import date

from ..data.repository import Repository
from ..engine.actions import (
    Action,
    cash_limit_action,
    employer_limit_action,
    freedom_action,
    ordered,
    over_budget_action,
    top_up_action,
)
from .budget import budget_view
from .cash_projection import cash_projection, projection_account
from .freedom import freedom_view
from .risk import Limits, risk_limits, risk_view


def open_actions(repository: Repository, today: date | None = None) -> list[Action]:
    today = today or date.today()
    found: list[Action] = []
    account_id = projection_account(repository)
    projection = cash_projection(repository, account_id, today) if account_id else None
    if projection is not None:
        names = {a.id: a.name for a in repository.list_accounts()}
        action = top_up_action(
            names.get(account_id or "", "the cash account"),
            projection.reserve_minor,
            projection.lowest,
            projection.first_below_reserve,
            projection.first_below_zero,
            today,
        )
        if action is not None:
            found.append(action)
    view = freedom_view(repository, today)
    if view is not None:
        base = view.baseline
        action = freedom_action(
            base.gap_minor, base.extra_per_year_minor, base.inputs.target, today
        )
        if action is not None:
            found.append(action)
    budget = budget_view(repository, today)
    if budget is not None:
        action = over_budget_action(budget.over, budget.year)
        if action is not None:
            found.append(action)
    risk = risk_view(repository) if risk_limits(repository) != Limits() else None
    if risk is not None:
        limits = risk.limits
        if limits.employer_share is not None and risk.employer_share is not None:
            action = employer_limit_action(
                risk.over_share_minor, risk.employer_share, limits.employer_share
            )
            if action is not None:
                found.append(action)
        if limits.months is not None and risk.cash_months is not None:
            action = cash_limit_action(risk.short_cash_minor, risk.cash_months, limits.months)
            if action is not None:
                found.append(action)
    return ordered(found)
