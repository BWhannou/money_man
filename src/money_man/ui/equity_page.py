"""Equity plan screen (UBS Equity Plus): cycles, vesting calendar, risks (ROADMAP.md §5)."""

from decimal import Decimal
from pathlib import Path

import flet as ft

from ..cli import (
    commit_equity_import,
    fetch_share_price,
    format_equity_preview,
    format_sale_preview,
    format_shares_balance,
    shares_balance_plan,
)
from ..config import default_workbook_path
from ..data.equity_import import read_portfolio_details
from ..data.equity_sale_import import SaleConfirmation, allocate_lots, read_sale_confirmation
from ..data.market_prices import Fetch, yahoo_quote
from ..data.portfolio_store import WITHHOLDING_KEY
from ..engine.equity import CycleResult
from ..models.equity_plan import EquityPlanSale
from ..services.investments import EquitySummary, equity_summary
from .employer_risk_view import employer_risk_section
from .investments_page import balance_button, parse_decimal
from .overview import GRID, TEXT_SECONDARY, tile
from .overview_model import format_chf
from .shell import AppContext, dropdown, heading, money_cell, note, subheading, text_field


def _pct(value: Decimal | None, digits: int = 1) -> str:
    return "-" if value is None else f"{value * 100:.{digits}f} %"


def _qty(value: Decimal | int) -> str:
    return f"{Decimal(value):,.3f}".replace(",", "'").rstrip("0").rstrip(".")


def equity_page(ctx: AppContext) -> list[ft.Control]:
    summary = ctx.read(lambda r: equity_summary(r))
    controls: list[ft.Control] = [
        heading("Equity plan"),
        note(
            "UBS Equity Plus: shares bought monthly from salary; 1 notional share per 3 bought, "
            "vesting on 1 March of plan year + 3 if still employed. Withholding at vesting is "
            "an unconfirmed assumption, measured from past deliveries."
        ),
        ft.Row(
            [
                ft.FilledButton(
                    content="Import portal export",
                    icon=ft.Icons.UPLOAD_FILE,
                    on_click=lambda _: ctx.page.run_task(pick_export, ctx),
                ),
                ft.OutlinedButton(
                    content="Import sale confirmation",
                    icon=ft.Icons.SELL,
                    on_click=lambda _: ctx.page.run_task(pick_sales, ctx),
                ),
                ft.OutlinedButton(
                    content="Fetch price (Yahoo)",
                    icon=ft.Icons.CLOUD_DOWNLOAD,
                    on_click=lambda _: fetch_price(ctx),
                ),
                ft.OutlinedButton(
                    content="Withholding assumption",
                    icon=ft.Icons.PERCENT,
                    on_click=lambda _: withholding_dialog(ctx, summary),
                ),
            ],
            spacing=12,
            wrap=True,
        ),
    ]
    if not summary.cycles:
        controls.append(
            note(
                "No plan data yet: import PortfolioDetails.csv from the UBS equity portal "
                "(or run money-man-import-equity)."
            )
        )
        return controls

    exposure = summary.exposure
    controls.append(
        ft.Row(
            [
                tile(
                    "Share price",
                    f"CHF {summary.price:.2f}" if summary.price is not None else "-",
                    f"on {summary.price_date}",
                ),
                tile(
                    "Purchased shares",
                    format_chf(summary.plan_value_minor or 0),
                    f"{summary.outstanding_shares} restricted, in net worth",
                ),
                tile(
                    "Unvested matches",
                    format_chf(exposure.unvested_gross_minor) if exposure else "-",
                    "not in net worth; lost if you leave",
                ),
                tile(
                    "After withholding",
                    format_chf(exposure.unvested_net_minor) if exposure else "-",
                    f"assuming {_pct(summary.withholding)} withheld",
                ),
                tile(
                    "Employer concentration",
                    _pct(exposure.share_of_net_worth) if exposure else "-",
                    f"of net worth; {_pct(exposure.share_of_liquid) if exposure else '-'} "
                    "of liquid",
                ),
            ],
            spacing=12,
            wrap=True,
        )
    )
    if exposure is not None and summary.plan_value_minor is not None:
        difference = exposure.owned_minor - summary.plan_value_minor
        if difference:
            controls.append(
                note(
                    f"The balance sheet shows {format_chf(exposure.owned_minor)} for the "
                    f"purchased shares; {summary.outstanding_shares} x CHF {summary.price:.2f} "
                    f"= {format_chf(summary.plan_value_minor)} "
                    f"({format_chf(difference, signed=True)}, usually a different price date)."
                )
            )
            if summary.account_id:
                account_id = summary.account_id
                name = ctx.read(lambda r: r.get_account(account_id).name)
                controls.append(balance_button(ctx, account_id, summary.plan_value_minor, name))
    measured = (
        f"measured {_pct(summary.withholding_measured)} on past deliveries"
        if summary.withholding_measured is not None
        else "no delivery yet to measure it"
    )
    controls.append(
        note(
            f"Withholding used for unvested cycles: {_pct(summary.withholding)} "
            f"({'your assumption' if summary.withholding_overridden else measured})."
        )
    )

    risk = employer_risk_section(ctx)
    if risk:
        controls.append(ft.Divider(color=GRID, height=32))
        controls += risk
    controls.append(ft.Divider(color=GRID, height=32))
    controls.append(subheading("Return per plan year, at today's price"))
    controls.append(
        note(
            "Value: shares bought plus matches after withholding (delivered shares once vested). "
            "Without plan: the same money in shares, no match. Sold shares count at their net "
            "proceeds (after fees); shares not recorded as sold, at today's price."
        )
    )
    controls.append(_cycle_header())
    for cycle in summary.cycles:
        controls.append(_cycle(cycle))
    for cycle in summary.cycles:
        unsold = _released_unsold(cycle)
        if unsold:
            controls.append(
                note(
                    f"Plan year {cycle.plan_year}: {unsold} released shares have no recorded "
                    "sale and are valued at today's price. If they were sold or moved, import "
                    "the confirmation of sale."
                )
            )

    controls.append(ft.Divider(color=GRID))
    controls.append(subheading("Sales"))
    if not summary.sales:
        controls.append(note("No sale recorded. Import the Equatex confirmations of sale (PDF)."))
    else:
        controls.append(
            ft.Row(
                [
                    ft.Text("Date", width=110, weight=ft.FontWeight.W_600),
                    ft.Text("Plan years", width=110, weight=ft.FontWeight.W_600),
                    money_cell("Shares", 80, bold=True),
                    money_cell("Price", 100, bold=True),
                    money_cell("Proceeds", 120, bold=True),
                    money_cell("Fees", 90, bold=True),
                    money_cell("Net", 120, bold=True),
                ],
                spacing=4,
            )
        )
        for sale in summary.sales:
            controls.append(_sale(ctx, sale))
        controls.append(
            note(
                f"Total net proceeds {format_chf(sum(s.net_minor for s in summary.sales))} "
                f"for {sum(s.quantity for s in summary.sales)} shares."
            )
        )

    controls.append(ft.Divider(color=GRID))
    controls.append(subheading("Vesting calendar"))
    if not summary.calendar:
        controls.append(note("Nothing left to vest."))
    else:
        controls.append(
            ft.Row(
                [
                    ft.Text("Date", width=110, weight=ft.FontWeight.W_600),
                    ft.Text("Plan year", width=90, weight=ft.FontWeight.W_600),
                    money_cell("Notional shares", 130, bold=True),
                    money_cell("Value", 130, bold=True),
                    money_cell("After withholding", 150, bold=True),
                    money_cell("Shares released", 130, bold=True),
                ]
            )
        )
        for event in summary.calendar:
            controls.append(
                ft.Row(
                    [
                        ft.Text(event.vest_date.isoformat(), width=110, size=13),
                        ft.Text(", ".join(map(str, event.plan_years)), width=90, size=13),
                        money_cell(_qty(event.notional), 130),
                        money_cell(format_chf(event.gross_minor), 130),
                        money_cell(format_chf(event.net_minor), 150, muted=True),
                        money_cell(str(event.restricted_shares or ""), 130),
                    ]
                )
            )
    return controls


def _cycle_header() -> ft.Control:
    cells = [
        ("Year", 60),
        ("Bought", 70),
        ("Cost", 120),
        ("Notional", 90),
        ("Delivered", 90),
        ("Sold", 60),
        ("Withheld", 80),
        ("Value", 120),
        ("Without plan", 120),
        ("Plan adds", 110),
        ("Return", 80),
        ("Per year", 80),
        ("Vests", 100),
    ]
    return ft.Row(
        [
            money_cell(label, width, bold=True)
            if label not in ("Year", "Vests")
            else ft.Text(label, width=width, weight=ft.FontWeight.W_600)
            for label, width in cells
        ],
        spacing=4,
    )


def _cycle(c: CycleResult) -> ft.Control:
    withheld = _pct(c.withholding, 1) + ("" if c.withholding_measured else "*")
    return ft.Row(
        [
            ft.Text(str(c.plan_year), width=60, size=13),
            money_cell(str(c.bought), 70),
            money_cell(format_chf(c.cost_minor), 120),
            money_cell(_qty(c.notional), 90),
            money_cell(_qty(c.delivered) if c.vested else "-", 90),
            money_cell(str(c.sold) if c.sold else "-", 60),
            money_cell(withheld, 80, muted=not c.withholding_measured),
            money_cell(format_chf(c.value_minor), 120),
            money_cell(format_chf(c.baseline_minor), 120, muted=True),
            money_cell(format_chf(c.plan_extra_minor, signed=True), 110),
            money_cell(_pct(c.total_return, 0), 80),
            money_cell(_pct(c.annual_return, 1), 80),
            ft.Text(
                "vested" if c.vested else c.vest_date.isoformat(),
                width=100,
                size=12,
                color=TEXT_SECONDARY,
            ),
        ],
        spacing=4,
    )


def _released_unsold(cycle: CycleResult) -> int:
    """Released and delivered shares of a vested cycle with no recorded sale."""
    if not cycle.vested:
        return 0
    released = cycle.bought - cycle.outstanding_bought + int(cycle.delivered)
    return max(released - cycle.sold, 0)


def _sale(ctx: AppContext, sale: EquityPlanSale) -> ft.Control:
    years = sorted({lot.plan_year for lot in sale.lots})

    def delete() -> None:
        ctx.change(lambda r: r.delete_equity_sale(sale.id), "Sale deleted (backup made).")

    return ft.Row(
        [
            ft.Text(sale.sale_date.isoformat(), width=110, size=13),
            ft.Text(", ".join(map(str, years)), width=110, size=13),
            money_cell(str(sale.quantity), 80),
            money_cell(f"{sale.price:.2f}", 100),
            money_cell(format_chf(sale.proceeds_minor), 120),
            money_cell(format_chf(sale.fees_minor), 90, muted=True),
            money_cell(format_chf(sale.net_minor), 120),
            ft.IconButton(
                icon=ft.Icons.DELETE_OUTLINE,
                tooltip=f"Delete sale {sale.transaction_ref}",
                on_click=lambda _: ctx.confirm(
                    "Delete this sale?",
                    f"{sale.quantity} shares sold on {sale.sale_date} "
                    f"({sale.transaction_ref}). A backup is made first.",
                    delete,
                    "Delete",
                ),
            ),
        ],
        spacing=4,
    )


def fetch_price(ctx: AppContext, fetch: Fetch = yahoo_quote) -> None:
    """Fetch and save the UBS share price from Yahoo (only the symbol is sent)."""
    update = ctx.read(lambda r: fetch_share_price(r, fetch))
    if update is None:
        ctx.notify("No price from Yahoo: check the internet connection.", error=True)
        return
    ctx.change(
        lambda r: r.commit_prices([update]),
        f"UBS share price CHF {update.chf_price:.2f} (close of {update.quote.day}) saved.",
    )


def withholding_dialog(ctx: AppContext, summary: EquitySummary) -> None:
    rate = text_field(
        "Withholding at vesting (%)",
        f"{summary.withholding * 100:.1f}",
        helper="Empty: use the rate measured on past deliveries",
        autofocus=True,
    )

    def save() -> bool:
        text = (rate.value or "").strip()
        value = None
        if text:
            percent = parse_decimal(text.rstrip("%"), "percentage")
            if not 0 <= percent < 100:
                raise ValueError("Enter a percentage between 0 and 100.")
            value = str((percent / 100).quantize(Decimal("0.0001")))
        return (
            ctx.change(
                lambda r: r.set_setting(WITHHOLDING_KEY, value) or True,
                "Assumption saved." if value else "Using the measured rate.",
            )
            is not None
        )

    ctx.form(
        "Withholding assumption",
        [
            rate,
            note(
                "Share of the vested notional shares not delivered (tax and social charges "
                "paid in shares). Unconfirmed: check it against the March payslips."
            ),
        ],
        save,
    )


async def pick_export(ctx: AppContext) -> None:
    picker = ft.FilePicker()
    ctx.page.services.append(picker)
    try:
        files = await picker.pick_files(
            dialog_title="UBS equity portal export (PortfolioDetails.csv)",
            initial_directory=str(default_workbook_path().parent),
            allowed_extensions=["csv"],
        )
    finally:
        ctx.page.services.remove(picker)
    if files and files[0].path:
        export_dialog(ctx, Path(files[0].path))


def export_dialog(ctx: AppContext, path: Path, fetch: Fetch = yahoo_quote) -> None:
    try:
        staged = read_portfolio_details(path)
    except (OSError, ValueError) as error:
        ctx.notify(str(error), error=True)
        return
    accounts = [a for a in ctx.read(lambda r: r.list_accounts()) if a.active]
    if not accounts:
        ctx.notify("Add an account first.", error=True)
        return
    guess = next((a.id for a in accounts if a.account_type == "employee_equity"), accounts[0].id)
    names = {a.id: a.name for a in accounts}
    account = dropdown("Purchased shares are in", list(names.items()), guess)
    balance = ft.Checkbox(value=True)
    yahoo = ctx.read(lambda r: fetch_share_price(r, fetch))

    def plan():
        chosen = account.value or ""
        if not chosen:
            return None
        return ctx.read(lambda r: shares_balance_plan(r, staged, chosen, yahoo))

    def show_plan() -> None:
        found = plan()
        balance.visible = found is not None
        if found is not None:
            balance.label = "Set the balance: " + format_shares_balance(
                found, names.get(account.value or "", "")
            )

    def select(_) -> None:
        show_plan()
        balance.update()

    show_plan()
    account.on_select = select

    def save() -> bool:
        if staged.errors:
            raise ValueError("The export has errors; nothing can be imported.")
        chosen = account.value or ""
        found = plan()
        keep = bool(balance.value)
        return (
            ctx.change(
                lambda r: commit_equity_import(r, chosen, staged, found, keep),
                f"Plan imported: {len(staged.purchases)} purchases, {len(staged.awards)} awards.",
            )
            is not None
        )

    form = ctx.form(
        "Import the equity plan",
        [
            ft.Text(
                format_equity_preview(staged), font_family="Consolas", size=11, selectable=True
            ),
            account,
            balance,
            note(
                "Replaces the plan with this export (it holds the full history). The name "
                "and user ID at the top of the file are never read. A backup is made first."
            ),
        ],
        save,
    )
    if isinstance(form.content, ft.Column):
        form.content.width = 640


async def pick_sales(ctx: AppContext) -> None:
    picker = ft.FilePicker()
    ctx.page.services.append(picker)
    try:
        files = await picker.pick_files(
            dialog_title="Equatex confirmations of sale (PDF)",
            initial_directory=str(default_workbook_path().parent),
            allowed_extensions=["pdf"],
            allow_multiple=True,
        )
    finally:
        ctx.page.services.remove(picker)
    paths = [Path(f.path) for f in files or [] if f.path]
    if paths:
        sales_dialog(ctx, paths)


def stage_sales(ctx: AppContext, paths: list[Path]) -> tuple[list[SaleConfirmation], list[str]]:
    """Read and trace each confirmation; already imported ones are reported, not staged."""

    def stage(r) -> tuple[list[SaleConfirmation], list[str]]:
        purchases, awards = r.equity_plan()
        known = {sale.transaction_ref for sale in r.equity_sales()}
        sold = r.equity_sold_quantities()
        staged: list[SaleConfirmation] = []
        messages: list[str] = []
        for path in paths:
            try:
                sale = read_sale_confirmation(path)
            except (OSError, ValueError) as error:
                messages.append(f"{path.name}: unreadable ({error})")
                continue
            if sale.transaction_ref in known:
                messages.append(f"{sale.source_file}: already imported, skipped.")
                continue
            allocate_lots(sale, purchases, awards, sold)
            for lot in sale.lots:
                sold[(lot.plan_year, lot.source)] = (
                    sold.get((lot.plan_year, lot.source), 0) + lot.quantity
                )
            known.add(sale.transaction_ref)
            staged.append(sale)
        return staged, messages

    return ctx.read(stage)


def sales_dialog(ctx: AppContext, paths: list[Path]) -> None:
    staged, messages = stage_sales(ctx, paths)
    accounts = [a for a in ctx.read(lambda r: r.list_accounts()) if a.active]
    if not accounts:
        ctx.notify("Add an account first.", error=True)
        return
    guess = next((a.id for a in accounts if a.account_type == "employee_equity"), accounts[0].id)
    account = dropdown("Shares were sold from", [(a.id, a.name) for a in accounts], guess)
    preview = "\n".join([format_sale_preview(sale) for sale in staged] + messages)

    def save() -> bool:
        if not staged:
            raise ValueError("Nothing new to import.")
        if any(sale.errors for sale in staged):
            raise ValueError("A confirmation has errors; nothing was imported.")
        chosen = account.value or ""

        def commit(r) -> int:
            for sale in staged:
                r.commit_equity_sale(chosen, sale)
            return len(staged)

        return ctx.change(commit, lambda n: f"{n} sale(s) imported.") is not None

    form = ctx.form(
        "Import sales",
        [
            ft.Text(
                preview or "Nothing to import.", font_family="Consolas", size=11, selectable=True
            ),
            account,
            note(
                "Only the sale figures are read: the name, address, user ID and bank account "
                "in the letter head are not. A backup is made before each sale is written."
            ),
        ],
        save,
    )
    if isinstance(form.content, ft.Column):
        form.content.width = 640
