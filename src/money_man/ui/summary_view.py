"""The Finance screen's first tab, under the actions: one line per tab with its key figure
(docs/finance.md). A click opens the tab."""

from collections.abc import Callable, Sequence
from datetime import date

import flet as ft

from ..engine.projects import CONSIDERING, DECIDED, Payment, Project
from ..engine.real_estate import Operation
from ..services.budget import BudgetView, total
from ..services.finance import FinanceViews
from ..services.freedom import FreedomView
from ..services.returns import ReturnsView
from ..services.risk import RiskView
from ..services.tax import TaxView
from .freedom_view import WIDTH, chf, francs, reached_text
from .next_franc_view import money
from .returns_view import percent
from .table_style import dot, header_row, line_row, text_cell
from .theme import FALL, GRID, OK

COLUMNS = (110, 220, 400)
# The key figure, what it means, and its colour (None: nothing to judge it by).
Line = tuple[str, str, str | None]


def freedom_line(view: FreedomView | None) -> Line:
    if view is None:
        return "–", "enter your birth date to see it", None
    base = view.baseline
    ahead = base.gap_minor >= 0
    return (
        f"Reached {reached_text(base)}",
        f"{francs(abs(base.gap_minor))} {'ahead' if ahead else 'short'} at the end of "
        f"{base.inputs.target.year} (Baseline)",
        OK if ahead else FALL,
    )


def budget_line(view: BudgetView | None) -> Line:
    if view is None:
        return "–", "it needs last year's spending", None
    everything = total(list(view.lines))
    if view.months_known:
        over = everything.over_minor
        side = "over" if over > 0 else "under"
        return (
            f"{chf(everything.spent_minor)} spent",
            f"{francs(abs(over))} {side} the {view.year} budget to date",
            FALL if over > 0 else OK,
        )
    detail = f"budget {view.year}"
    if view.leaves:
        detail += f", leaves {francs(view.leaves.left_minor)} to save and invest"
    return chf(everything.budget_minor), detail, None


def returns_line(view: ReturnsView | None) -> Line:
    accounts = view.accounts if view else ()
    compared = [a for a in accounts if a.invested and a.compared and a.rate is not None]
    if view is None or not compared:
        return "–", "it needs a December balance sheet and one after", None
    largest = max(compared, key=lambda a: a.average_minor)
    behind = largest.behind_index
    detail = f"in {view.year}; the world index is not known"
    if behind is not None:
        detail = (
            f"same money in the world index: {percent(largest.index_rate)} in {view.year}; "
            "largest account shown"
        )
    colour = None if behind is None else FALL if behind else OK
    return f"{largest.name} {percent(largest.rate)}", detail, colour


def risk_line(view: RiskView | None) -> Line:
    if view is None or view.employer_share is None or view.cash_months is None:
        return "–", "it needs a balance sheet and the monthly outflows", None
    limits = view.limits
    colour = None
    if limits.employer_share is not None or limits.months is not None:
        colour = FALL if view.over_share_minor or view.short_cash_minor else OK
    return (
        f"Cash covers {view.cash_months:.1f} months",
        f"UBS shares {view.employer_share * 100:.1f} % of net worth",
        colour,
    )


def tax_line(view: TaxView | None) -> Line:
    if view is None:
        return "–", "it needs a balance sheet", None
    room = f"{chf(view.room_3a_minor)} of 3a room"
    if view.marginal is None:
        return room, f"in {view.year}; enter the last return to see the rates", None
    return room, f"in {view.year}; CHF {view.marginal * 100:.0f} tax on the next CHF 100", None


def loan_line(op: Operation | None) -> Line:
    if op is None or op.loan is None or op.loan_status is None:
        return "–", "compare the uses of an amount", None
    currency = op.loan.currency
    detail = f"loan at {op.loan.terms.annual_rate * 100:.2f} %"
    if op.equity is not None and op.equity < 0:
        detail += f"; selling would leave {money(currency, -op.equity)} of it to pay"
    return f"{money(currency, op.loan_status.balance)} to repay", detail, None


def projects_line(projects: Sequence[tuple[Project, tuple[Payment, ...]]]) -> Line:
    decided = [(p, lines) for p, lines in projects if p.status == DECIDED]
    considered = sum(1 for p, _ in projects if p.status == CONSIDERING)
    if not decided:
        return "–", f"{considered} being considered" if considered else "none yet", None
    lines = [x for _, found in decided for x in found]
    late = sum(1 for x in lines if x.to_confirm(date.today()))
    left = sum(x.amount_minor for x in lines if not x.paid)
    names = ", ".join(p.name for p, _ in decided)
    if late:
        return f"{chf(left)} left to pay", f"{late} payment(s) to confirm", FALL
    return f"{chf(left)} left to pay", names, None


def summary_table(views: FinanceViews, open_tab: Callable[[str], None]) -> list[ft.Control]:
    lines = {
        "Freedom": freedom_line(views.freedom),
        "Budget": budget_line(views.budget),
        "Returns": returns_line(views.returns),
        "Risk": risk_line(views.risk),
        "Tax": tax_line(views.tax),
        "Next franc": loan_line(views.loan),
        "Projects": projects_line(views.projects),
    }
    titles = ("Topic", "Today", "")
    found: list[ft.Control] = [
        header_row(
            [text_cell(t, w, muted=True, size=12) for t, w in zip(titles, COLUMNS, strict=True)],
            WIDTH,
        )
    ]
    for tab, (figure, detail, colour) in lines.items():
        found.append(
            ft.Container(
                line_row(
                    [
                        text_cell(tab, COLUMNS[0]),
                        text_cell(figure, COLUMNS[1], bold=True),
                        text_cell(detail, COLUMNS[2], muted=True, size=12),
                        dot(colour or GRID),
                        ft.Icon(ft.Icons.CHEVRON_RIGHT, size=18),
                    ],
                    WIDTH,
                ),
                on_click=lambda _, t=tab: open_tab(t),
                ink=True,
                width=WIDTH,
                tooltip=f"Open {tab}",
            )
        )
    return found
