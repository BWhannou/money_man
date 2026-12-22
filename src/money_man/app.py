"""Desktop entry point (Stage 1). Run with ``money-man`` or ``python -m money_man.app``."""

import os

import flet as ft

from .access import is_local, passcode_set
from .config import database_path
from .data.database import Database
from .data.repository import Repository
from .services.cash_flow import new_money
from .services.flows import refresh_estimated_flows
from .services.structure import structure_summary
from .services.sub_accounts import apply_due_increments
from .services.year_check import set_loss_account, year_check
from .ui.balance_page import balance_page
from .ui.cash_flow_page import cash_flow_page
from .ui.cash_projection_page import cash_projection_page
from .ui.checklist_page import checklist_page
from .ui.data_page import data_page
from .ui.equity_page import equity_page
from .ui.finance_page import actions_banner, finance_page
from .ui.flows_page import flows_page
from .ui.forecast_page import forecast_page
from .ui.goals_page import goals_page
from .ui.investments_page import investments_page
from .ui.overview import SURFACE, TEXT_PRIMARY, TEXT_SECONDARY, overview_view
from .ui.overview_model import OverviewModel, build_overview
from .ui.real_estate_page import real_estate_page
from .ui.shell import AppContext
from .ui.structure_view import structure_view
from .ui.theme import app_theme
from .ui.transactions_page import transactions_page
from .ui.transfers_page import transfers_page
from .ui.unlock import unlock


def overview_page(ctx: AppContext) -> list[ft.Control]:
    def overview(r: Repository) -> OverviewModel | None:
        rows = r.entry_rows()
        return build_overview(rows, new_money(r), year_check(r, rows))

    model = ctx.read(overview)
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

    def mark_loss(account_id: str, loss: bool) -> None:
        ctx.change(
            lambda r: set_loss_account(r, account_id, loss),
            "Counted as a loss, apart from the market." if loss else "Counted as market again.",
        )

    controls = actions_banner(ctx) + overview_view(model, mark_loss)
    structure = ctx.read(structure_summary)
    if structure is not None:
        controls += structure_view(structure)
    return controls


PAGES = [
    ("Overview", ft.Icons.DASHBOARD, overview_page),
    ("Finance", ft.Icons.BUSINESS_CENTER_OUTLINED, finance_page),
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


async def main(page: ft.Page) -> None:
    page.title = "Money Man"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.theme = app_theme()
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
        # The 3a's units grow on the 1st of each month from its standing order.
        apply_due_increments(Repository(database))

    def start() -> None:
        page.controls.clear()
        context = AppContext(page, path, PAGES)
        page.add(context.layout())
        context.render()

    if page.web and not is_local(page.client_ip):
        await unlock(page, path, start)  # another device: the passcode first
        return
    start()


def run() -> None:
    ft.run(main)


WEB_PORT = 8551


def run_web(argv: list[str] | None = None) -> None:
    """The same app in the default browser, at http://localhost:8551 (``--port N`` to change).

    It opens the same database as the desktop app (``MONEY_MAN_DB`` if set): do not edit in
    both at once.
    """
    import argparse

    parser = argparse.ArgumentParser(
        prog="money-man-web", description="Open Money Man in the browser."
    )
    parser.add_argument("--port", type=int, default=WEB_PORT)
    parser.add_argument(
        "--phone",
        action="store_true",
        help="also accept other devices on the network (they enter the passcode set in Data)",
    )
    args = parser.parse_args(argv)
    host = "127.0.0.1"  # this computer only
    if args.phone:
        if os.environ.get("FORWARDED_ALLOW_IPS"):
            raise SystemExit(
                "FORWARDED_ALLOW_IPS is set: another device could pass for this computer. "
                "Unset it to use --phone."
            )
        with Database(database_path()) as database:
            database.migrate()
            if not passcode_set(Repository(database)):
                raise SystemExit(
                    "Set a passcode first: open Money Man on this computer, Data, Phone access."
                )
        host = None  # every network interface; the browser here still opens 127.0.0.1
        address = lan_address()
        print(
            f"Money Man on http://localhost:{args.port}; on your phone (same Wi-Fi): "
            f"http://{address or "<this computer's address>"}:{args.port} (Ctrl+C to stop)"
        )
    else:
        print(f"Money Man on http://localhost:{args.port}, this computer only (Ctrl+C to stop)")
    ft.run(main, view=ft.AppView.WEB_BROWSER, port=args.port, host=host)


def lan_address() -> str | None:
    """This computer's address on the local network (no packet is sent)."""
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("10.255.255.255", 1))
            return probe.getsockname()[0]
    except OSError:
        return None


if __name__ == "__main__":
    run()
