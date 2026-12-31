"""The open actions, gathered from each source (docs/finance.md)."""

from datetime import date

from ..data.repository import Repository
from ..engine.actions import (
    Action,
    cash_limit_action,
    declare_action,
    employer_limit_action,
    freedom_action,
    ordered,
    over_budget_action,
    pillar_3a_action,
    top_up_action,
)
from ..engine.tax import max_3a_minor, saved_by
from .budget import budget_view
from .cash_projection import cash_projection, projection_account
from .finance import FinanceViews
from .freedom import freedom_view
from .risk import Limits, risk_limits, risk_view
from .tax import paid_3a_minor, tax_view


def open_actions(
    repository: Repository, today: date | None = None, views: FinanceViews | None = None
) -> list[Action]:
    """``views``: already computed for the same day, so they are not computed again."""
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
    view = views.freedom if views else freedom_view(repository, today)
    if view is not None:
        base = view.baseline
        action = freedom_action(
            base.gap_minor, base.extra_per_year_minor, base.inputs.target, today
        )
        if action is not None:
            found.append(action)
    budget = views.budget if views else budget_view(repository, today)
    if budget is not None:
        action = over_budget_action(budget.over, budget.year, budget.everyday)
        if action is not None:
            found.append(action)
    risk = None
    if risk_limits(repository) != Limits():
        risk = views.risk if views else risk_view(repository)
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
    found += _tax_actions(repository, today)
    return ordered(found)


def _tax_actions(repository: Repository, today: date) -> list[Action]:
    if today.month not in (1, 2, 3, 12):
        return []
    tax = tax_view(repository)
    if tax is None:
        return []
    actions: list[Action | None] = []
    if today.month == 12:
        room = max(0, max_3a_minor(today.year) - paid_3a_minor(repository, today.year))
        if paid_3a_minor(repository, today.year):  # someone who pays into one
            saved = saved_by(tax.last, today.year, room) if tax.last else None
            actions.append(pillar_3a_action(room, saved, today))
    elif tax.last is not None and tax.last.year < today.year - 1:
        actions.append(declare_action([a.name for a in tax.missing], today))
    return [a for a in actions if a is not None]
