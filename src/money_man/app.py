"""Desktop entry point (Stage 1). Run with ``money-man`` or ``python -m money_man.app``."""

import flet as ft

from .config import database_path
from .data.database import Database
from .data.repository import Repository
from .services import refresh_estimated_flows, structure_summary
from .ui.balance_page import balance_page
from .ui.cash_flow_page import cash_flow_page
from .ui.cash_projection_page import cash_projection_page
from .ui.checklist_page import checklist_page
from .ui.data_page import data_page
from .ui.equity_page import equity_page
from .ui.flows_page import flows_page
from .ui.forecast_page import forecast_page
from .ui.goals_page import goals_page
from .ui.investments_page import investments_page
from .ui.overview import SURFACE, TEXT_PRIMARY, TEXT_SECONDARY, overview_view
from .ui.overview_model import build_overview
from .ui.real_estate_page import real_estate_page
from .ui.shell import AppContext
from .ui.structure_view import structure_view
from .ui.transactions_page import transactions_page
from .ui.transfers_page import transfers_page


def overview_page(ctx: AppContext) -> list[ft.Control]:
    model = build_overview(ctx.read(lambda r: r.entry_rows()))
    if model is None:
        return [
            ft.Text("Money Man", size=28, weight=ft.FontWeight.BOLD, color=TEXT_PRIMARY),
            ft.Text("No balance snapshots yet.", color=TEXT_PRIMARY),
            ft.Text(
                "Import the workbook with:  money-man-import --commit, or add accounts and "
                "balances in Balance sheet.",
                color=TEXT_SECONDARY,
                selectable=True,
            ),
        ]
    controls = overview_view(model)
    structure = ctx.read(structure_summary)
    if structure is not None:
        # The structure charts go between the history chart and the balance-sheet table.
        table_at = next(i for i, c in enumerate(controls) if isinstance(c, ft.Divider))
        controls[table_at:table_at] = structure_view(structure)
    return controls


PAGES = [
    ("Overview", ft.Icons.DASHBOARD, overview_page),
    ("This month", ft.Icons.CHECKLIST, checklist_page),
    ("Goals", ft.Icons.FLAG_OUTLINED, goals_page),
    ("Balance sheet", ft.Icons.ACCOUNT_BALANCE, balance_page),
    ("Cash flow", ft.Icons.PIE_CHART_OUTLINE, cash_flow_page),
    ("Cash projection", ft.Icons.TIMELINE, cash_projection_page),
    ("Forecast", ft.Icons.TRENDING_UP, forecast_page),
    ("Transactions", ft.Icons.RECEIPT_LONG, transactions_page),
    ("Investments", ft.Icons.SHOW_CHART, investments_page),
    ("Equity plan", ft.Icons.WORK_OUTLINE, equity_page),
    ("Real estate", ft.Icons.HOME_WORK, real_estate_page),
    ("Transfers", ft.Icons.SWAP_HORIZ, transfers_page),
    ("Flows", ft.Icons.INSIGHTS, flows_page),
    ("Data", ft.Icons.BACKUP, data_page),
]


def main(page: ft.Page) -> None:
    page.title = "Money Man"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.bgcolor = SURFACE
    page.padding = 0

    path = database_path()
    with Database(path) as database:
        migrated = database.migrate()
        flows_missing = database.connection.execute(
            "SELECT NOT EXISTS (SELECT 1 FROM estimated_flows)"
            " AND (SELECT COUNT(*) FROM balance_snapshots) > 1"
        ).fetchone()[0]
        if migrated or flows_missing:
            refresh_estimated_flows(Repository(database))

    context = AppContext(page, path, PAGES)
    page.add(context.layout())
    context.render()


def run() -> None:
    ft.run(main)


if __name__ == "__main__":
    run()
