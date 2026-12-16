"""Cash flow screen: the month's cash flow statement (earned, spent, saved) and its imports."""

import calendar
from datetime import date
from decimal import Decimal
from pathlib import Path

import flet as ft

from ..cli import format_payslip_preview, payslip_replacements
from ..config import default_workbook_path
from ..data.income_import import SCPI, stage_receipt
from ..data.market_prices import FetchHistory, yahoo_history
from ..data.payslip_import import Payslip, read_payslip
from ..engine.cash_flow_statement import Line, Statement
from ..services import CashFlowView
from .charts import section
from .forms import parse_amount, parse_date
from .overview import GRID, TEXT_SECONDARY
from .overview_model import format_chf
from .shell import AppContext, money_cell, note, text_field

SECTIONS = (
    ("income", "Income"),
    ("spending", "Spending (living)"),
    ("saving", "Saving (safety: cash and savings accounts)"),
    ("investment", "Investment (future freedom)"),
)
ROLES = (("spending", "Spending"), ("saving", "Saving"), ("investment", "Investment"))


def _row(
    label: str,
    cells: list[str],
    bold: bool = False,
    muted: bool = False,
    muted_cells: tuple[bool, ...] = (),
) -> ft.Control:
    greyed = [muted or (i < len(muted_cells) and muted_cells[i]) for i in range(len(cells))]
    return ft.Row(
        [
            ft.Text(
                label,
                width=300,
                size=13,
                weight=ft.FontWeight.W_600 if bold else None,
                color=TEXT_SECONDARY if muted else None,
            )
        ]
        + [
            money_cell(text, 140, bold=bold, muted=g) for text, g in zip(cells, greyed, strict=True)
        ],
        spacing=8,
    )


def _amount(line: Line) -> str:
    return "-" if line.amount_minor == 0 and not line.total else format_chf(line.amount_minor)


def statement_table(
    month: Statement,
    year: Statement,
    month_label: str,
    year_label: str,
    month_incomplete: bool = False,
) -> list[ft.Control]:
    """Two columns; the year's lines include every line of the month (the year covers it),
    unless the month is incomplete (no payslip yet): then its column is greyed, without
    shares, and the year stops before it."""
    grey = (month_incomplete, False)
    controls: list[ft.Control] = [_row("", [month_label, year_label], bold=True, muted_cells=grey)]
    in_month = {(line.label, line.group): line for line in month.lines}
    for key, title in SECTIONS:
        controls.append(ft.Divider(color=GRID, height=8))
        controls.append(ft.Text(title, size=14, weight=ft.FontWeight.W_600))
        for line in (line for line in year.lines if line.section == key):
            other = in_month.get((line.label, line.group))
            controls.append(
                _row(
                    ("    " if line.detail else "") + line.label,
                    [_amount(other) if other else "-", _amount(line)],
                    bold=line.total,
                    muted=line.detail,
                    muted_cells=grey,
                )
            )
    controls.append(ft.Divider(color=GRID, height=8))
    controls.append(ft.Text("Share of after-tax income", size=14, weight=ft.FontWeight.W_600))
    for role, label in ROLES:
        rates = [None if month_incomplete else month.rate(role), year.rate(role)]
        controls.append(_row(label, ["-" if r is None else f"{r:.1%}" for r in rates]))
    return controls


def _check_rows(view: CashFlowView) -> list[ft.Control]:
    """The statement's saving against the balance sheets, and what is not explained."""
    checks = [view.month_check, view.year_check]
    if all(c is None for c in checks):
        return []

    def cells(value) -> list[str]:
        return ["-" if c is None else format_chf(value(c)) for c in checks]

    controls: list[ft.Control] = [
        ft.Divider(color=GRID, height=8),
        ft.Text("Check against the balance sheets", size=14, weight=ft.FontWeight.W_600),
        _row("Saving in the statement", cells(lambda c: c.saving_minor)),
        _row("Kept in cash and savings, less the cards", cells(lambda c: c.kept_minor)),
        _row("Not explained", cells(lambda c: c.not_explained_minor), bold=True),
    ]
    windows = [
        f"{label}: balance sheets of {c.start} and {c.end}"
        for label, c in (("month", view.month_check), ("year", view.year_check))
        if c is not None
    ]
    controls.append(
        note(
            "; ".join(windows) + ". Not explained above 0: money left cash and savings "
            "without being recorded: a transfer to an investment account not entered as a "
            "trade or a standing order, or spending the app does not see (another card, a "
            "current account, cash). Below 0: money came in without being recorded. The "
            "balance sheets are taken mid-month, so one month is off by a few days of flows; "
            "read the year."
        )
    )
    year = view.year_check
    income = view.year_statement.after_tax_income_minor
    if year is not None and income > 0 and abs(year.not_explained_minor) > 0.05 * income:
        controls.append(
            note(
                f"The year's gap is {abs(year.not_explained_minor) / income:.0%} of after-tax "
                "income: the split between saving and investment is not reliable until the "
                "missing transfers are recorded (Investments: trades; Cash flow: standing "
                "orders)."
            )
        )
    return controls


def cash_flow_section(ctx: AppContext, view: CashFlowView) -> list[ft.Control]:
    controls = section(
        "Cash flow statement",
        "What was earned, and what it went to: spending (living), saving (safety: kept in "
        "cash and savings accounts) and investment (future freedom: everything else, with "
        "the pension, the equity plan and the SCPI loan principal). The employer's pension "
        "contribution and vested matching shares are income and investment.",
    )
    controls.append(
        ft.Row(
            [
                ft.OutlinedButton(
                    content="Import payslips",
                    icon=ft.Icons.RECEIPT_LONG,
                    on_click=lambda _: ctx.page.run_task(pick_payslips, ctx),
                ),
                ft.OutlinedButton(
                    content="Add SCPI income",
                    icon=ft.Icons.ADD,
                    on_click=lambda _: scpi_dialog(ctx),
                ),
            ],
            spacing=12,
        )
    )
    year = view.month[:4]
    year_label = f"{year} to date"
    if view.year_to != view.month:
        year_label = f"Jan to {calendar.month_abbr[int(view.year_to[5:7])]} {year}"
    controls += statement_table(
        view.month_statement,
        view.year_statement,
        view.month + (" (incomplete)" if view.incomplete else ""),
        year_label,
        view.incomplete,
    )
    if view.incomplete:
        controls.append(
            note(
                f"{view.month} has no payslip yet: its column (greyed) shows its costs without "
                "its income, so its saving is not meaningful"
                + (
                    f"; the year column stops at {view.year_to}."
                    if view.year_to != view.month
                    else "."
                )
            )
        )
    controls += _check_rows(view)
    granted = [g for g in (view.granted_month, view.granted_year) if g is not None]
    if any(g.quantity for g in granted):
        controls.append(ft.Divider(color=GRID, height=8))
        controls.append(ft.Text("Contingent (not counted)", size=14, weight=ft.FontWeight.W_600))
        controls.append(
            _row(
                "Matching shares granted (after tax)",
                [format_chf(g.net_minor) if g.quantity else "-" for g in granted],
            )
        )
        controls.append(
            _row(
                "    notional shares",
                [f"{g.quantity:.3f}" if g.quantity else "-" for g in granted],
                muted=True,
            )
        )
        if view.granted_month is not None and view.granted_month.quantity:
            vests = ", ".join(str(d) for d in view.granted_month.vest_dates)
            controls.append(
                note(
                    f"This month's grant vests on {vests} if you are still employed; valued "
                    "at the grant-day price, less the tax usually withheld in shares."
                )
            )
    gaps = []
    if view.year_inputs.payslip_count < view.year_months:
        gaps.append(
            f"{view.year_inputs.payslip_count} payslip(s) for {view.year_months} month(s) this year"
        )
    if gaps:
        controls.append(note("Missing: " + "; ".join(gaps) + "."))
    unclassified = view.month_inputs.uncategorized_inflow_minor
    if unclassified:
        controls.append(
            note(
                f"Not counted: {format_chf(unclassified)} of money in without a category this "
                "month. Put it in an income category if it is income."
            )
        )
    if view.unvested is not None:
        u = view.unvested
        controls.append(
            note(
                f"Contingent, not counted: unvested matching shares worth about "
                f"{format_chf(u.net_minor)} after tax ({format_chf(u.gross_minor)} before), at "
                f"the latest price; the first vest on {u.first_vest}. They count as income "
                "and investment in the month they vest."
            )
        )
    controls.append(
        note(
            "Inputs: the payslips, the SCPI distributions entered here, the SC card's "
            "statements (discretionary spending; money into the card is ignored) and the "
            "fixed costs below (rent, insurance, bills, subscriptions, income tax, standing "
            "orders, placed by the account they are paid into), the employer's pension "
            "contribution (Forecast) and the matching shares delivered (Equity plan). "
            "The SCPI loan comes from "
            "its schedule at the latest EUR/CHF rate, investment buys and sales from the "
            "trades recorded on Investments."
        )
    )
    return controls


async def pick_payslips(ctx: AppContext) -> None:
    picker = ft.FilePicker()
    ctx.page.services.append(picker)
    try:
        files = await picker.pick_files(
            dialog_title="UBS payslips (PDF)",
            initial_directory=str(default_workbook_path().parent),
            allowed_extensions=["pdf"],
            allow_multiple=True,
        )
    finally:
        ctx.page.services.remove(picker)
    paths = [Path(f.path) for f in files or [] if f.path]
    if paths:
        payslips_dialog(ctx, paths)


def payslips_dialog(ctx: AppContext, paths: list[Path], reader=read_payslip) -> None:
    slips: list[Payslip] = []
    problems: list[str] = []
    for path in paths:
        try:
            slips.append(reader(path))
        except (OSError, ValueError) as error:
            problems.append(f"{path.name}: {error}")
    good = [s for s in slips if not s.errors]
    known = {s.month for s in ctx.read(lambda r: r.payslips())}

    def save() -> bool:
        if not good:
            raise ValueError("No payslip can be imported.")
        return (
            ctx.change(
                lambda r: r.commit_payslips(good),
                lambda result: (
                    f"{result[0]} payslip(s) imported." + "".join(f" {n}." for n in notes)
                ),
            )
            is not None
        )

    notes = payslip_replacements(good, known)
    form = ctx.form(
        "Import payslips",
        [
            ft.Text(
                format_payslip_preview(slips), font_family="Consolas", size=11, selectable=True
            ),
            *(note(p) for p in problems),
            note(
                "Only the pay lines are read: the name, address, personnel number and bank "
                "account are never stored. A backup is made first."
                + "".join(f" {n}." for n in notes)
            ),
        ],
        save,
    )
    if isinstance(form.content, ft.Column):
        form.content.width = 760


def _plain(amount: Decimal) -> str:
    return f"{amount:,.2f}".replace(",", "'")


def scpi_dialog(ctx: AppContext, fetch: FetchHistory = yahoo_history) -> None:
    """Enter one SCPI distribution as received: date and amount in the SCPI's currency
    (EUR), valued in CHF at the month's Yahoo close unless a rate is typed."""
    holdings = ctx.read(lambda r: r.real_estate_holdings())
    currency = holdings[0].currency if holdings else "EUR"
    fallback, recent = ctx.read(lambda r: (r.fx_rate(currency), r.income_receipts(SCPI)[-6:]))
    day = text_field("Date received", date.today().isoformat(), width=200)
    amount = text_field(f"Amount ({currency})", width=200)
    rate = text_field(f"{currency}/CHF rate (blank: Yahoo, month close)", width=320)

    def save() -> bool:
        typed = (rate.value or "").strip().replace(",", ".")
        staged = stage_receipt(
            parse_date(day.value or ""),
            Decimal(parse_amount(amount.value or "", allow_negative=False)) / 100,
            currency,
            Decimal(typed) if typed else None,
            fetch,
            fallback,
        )
        receipt = staged.receipts[0]
        warning = "".join(f" {m}" for severity, m in staged.issues if severity == "warning")
        shown = "" if receipt.fx_rate is None else f" at {receipt.fx_rate:.4f}"
        return (
            ctx.change(
                lambda r: r.commit_income_receipts(staged.receipts),
                lambda added: (
                    f"SCPI income of {currency} {_plain(receipt.amount)} on "
                    f"{receipt.receipt_date}: {format_chf(receipt.chf_minor)}{shown}.{warning}"
                    if added
                    else "This distribution is already stored."
                ),
            )
            is not None
        )

    def remove(receipt_id: str) -> None:
        ctx.close(form)
        ctx.change(lambda r: r.delete_income_receipt(receipt_id), "Distribution deleted.")

    fields: list[ft.Control] = [
        day,
        amount,
        rate,
        note(
            "As received from the SCPI. Only distributions entered here (or imported "
            "earlier) count as SCPI income."
        ),
    ]
    if recent:
        fields.append(ft.Text("Latest distributions", size=13, weight=ft.FontWeight.W_600))
        for r in reversed(recent):
            fields.append(
                ft.Row(
                    [
                        ft.Text(
                            f"{r.receipt_date}   {r.currency} {_plain(r.amount)}",
                            width=220,
                            size=12,
                        ),
                        ft.Text(format_chf(r.chf_minor), width=120, size=12),
                        ft.IconButton(
                            icon=ft.Icons.DELETE_OUTLINE,
                            tooltip="Delete",
                            on_click=lambda _, rid=r.id: remove(rid),
                        ),
                    ],
                    spacing=8,
                )
            )
    form = ctx.form("Add SCPI income", fields, save)
    if isinstance(form.content, ft.Column):
        form.content.width = 480
