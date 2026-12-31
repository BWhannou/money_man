"""Cash flow screen: the month's cash flow statement (earned, spent, saved) and its imports."""

import calendar
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from pathlib import Path

import flet as ft

from ..cli import format_payslip_preview, payslip_replacements
from ..config import PAYSLIPS
from ..data.income_import import SCPI, stage_receipt
from ..data.market_prices import FetchHistory, yahoo_history
from ..data.payslip_import import Payslip, read_payslip
from ..engine.cash_flow_statement import Line, Statement
from ..models.money import from_minor
from ..models.month import Month
from ..services.cash_flow import CashFlowView
from .file_picker import import_files
from .forms import parse_amount, parse_date
from .overview import TEXT_SECONDARY
from .overview_model import format_chf
from .shell import AppContext, money_cell, note, text_field
from .table_style import (
    ROLE_COLORS,
    ROLE_WORDS,
    ROW_SPACING,
    badge,
    card,
    dot,
    group_row,
    header_row,
    line_row,
    text_cell,
    warning,
)
from .theme import HERO, tile_box

# (label, words under it) per section; the section's last line is its total, on the group row.
SECTIONS = (
    ("income", "Income", "after tax, with the employer's money"),
    ("spending", "Spending", "living"),
    ("saving", "Saving", "safety: cash and savings accounts"),
    ("investment", "Investment", "future freedom"),
)
ROLES = (("spending", "Spending"), ("saving", "Saving"), ("investment", "Investment"))
LABEL_W, COL_W = 380, 150
TABLE_W = LABEL_W + 2 * COL_W + 2 * ROW_SPACING + 16
CARD_LABEL_W = LABEL_W - 28  # the cards' columns line up with the table's


def _amount(line: Line) -> str:
    return "–" if line.amount_minor == 0 and not line.total else format_chf(line.amount_minor)


def _ordered(lines: list[Line], section: str) -> list[Line]:
    """Spending lists a breakdown before its line (fixed costs, the card): put it after."""
    if section != "spending":
        return lines
    out: list[Line] = []
    details: list[Line] = []
    for line in lines:
        if line.detail:
            details.append(line)
        else:
            out += [line, *details]
            details = []
    return out + details


def statement_table(
    month: Statement,
    year: Statement,
    month_label: str,
    year_label: str,
    month_incomplete: bool = False,
    refresh: Callable[[], None] = lambda: None,
) -> list[ft.Control]:
    """Two columns; the year's lines include every line of the month (the year covers it),
    unless the month is incomplete (no payslip yet): then its column is greyed and the year
    stops before it. The fixed costs and the card fold their categories: a click on the line
    opens them (``refresh`` redraws the page in place)."""
    grey = month_incomplete
    controls: list[ft.Control] = [
        header_row(
            [
                text_cell("", LABEL_W),
                text_cell(month_label, COL_W, muted=True, right=True, size=12),
                text_cell(year_label, COL_W, muted=True, right=True, size=12),
            ],
            TABLE_W,
        )
    ]
    in_month = {(line.label, line.group): line for line in month.lines}

    def cells(line: Line, bold: bool = False, muted: bool = False) -> list[ft.Control]:
        other = in_month.get((line.label, line.group))
        return [
            money_cell(_amount(other) if other else "–", COL_W, bold=bold, muted=muted or grey),
            money_cell(_amount(line), COL_W, bold=bold, muted=muted),
        ]

    for key, title, words in SECTIONS:
        lines = [line for line in year.lines if line.section == key]
        if not lines:
            continue
        head: list[ft.Control] = [ft.Text(title, weight=ft.FontWeight.W_600), note(words)]
        if key in ROLE_COLORS:
            head.insert(0, dot(ROLE_COLORS[key]))
        controls.append(
            group_row(
                [
                    ft.Row(head, spacing=6, width=LABEL_W),
                    *cells(lines[-1], bold=True),
                ],
                TABLE_W,
            )
        )
        ordered = _ordered(lines[:-1], key)
        for i, line in enumerate(ordered):
            if line.detail and key == "spending":
                continue  # inside its line's fold, below
            indent = 30 if line.detail else 14
            details: list[Line] = []
            if key == "spending":
                for after in ordered[i + 1 :]:
                    if not after.detail:
                        break
                    details.append(after)
            if not details:
                controls.append(
                    line_row(
                        [
                            text_cell(
                                line.label,
                                LABEL_W - indent,
                                bold=line.total,
                                muted=line.detail,
                                size=12 if line.detail else 13,
                            ),
                            *cells(line, bold=line.total, muted=line.detail),
                        ],
                        TABLE_W,
                        indent=indent,
                        subtotal=line.total,
                    )
                )
                continue
            controls += _fold(line, details, cells, refresh)

    # The three uses add up to the income they come from.
    def uses(s: Statement) -> str:
        return format_chf(s.spending_minor + s.saving_minor + s.investment_minor)

    controls.append(
        line_row(
            [
                text_cell("Spending + saving + investment = income", LABEL_W, bold=True),
                money_cell(uses(month), COL_W, bold=True, muted=grey),
                money_cell(uses(year), COL_W, bold=True),
            ],
            TABLE_W,
            subtotal=True,
        )
    )
    return controls


def _fold(
    line: Line,
    details: list[Line],
    cells: Callable[..., list[ft.Control]],
    refresh: Callable[[], None],
) -> list[ft.Control]:
    """A line that opens on a click to show its categories (closed at first)."""
    chevron = ft.Icon(ft.Icons.CHEVRON_RIGHT, size=16, color=TEXT_SECONDARY)
    inside = ft.Column(
        [
            line_row(
                [
                    text_cell(detail.label, LABEL_W - 52, muted=True, size=12),
                    *cells(detail, muted=True),
                ],
                TABLE_W,
                indent=52,
            )
            for detail in details
        ],
        spacing=0,
        visible=False,
    )

    def toggle(_) -> None:
        inside.visible = not inside.visible
        chevron.icon = ft.Icons.EXPAND_MORE if inside.visible else ft.Icons.CHEVRON_RIGHT
        refresh()

    head = line_row(
        [
            ft.Row(
                [
                    chevron,
                    text_cell(line.label, LABEL_W - 14 - 22),
                ],
                spacing=6,
                width=LABEL_W - 14,
            ),
            *cells(line),
        ],
        TABLE_W,
        indent=14,
    )
    assert isinstance(head, ft.Container)
    head.on_click = toggle
    head.tooltip = "Show or hide the categories"
    return [head, inside]


def summary_tile(view: CashFlowView, year_label: str) -> ft.Control:
    """After-tax income and what it went to: one bar in the three roles' colours."""
    year = view.year_statement
    income = year.after_tax_income_minor
    top_right: list[ft.Control] = []
    if view.incomplete:
        top_right = [
            ft.Text(str(view.month), size=12, color=TEXT_SECONDARY),
            badge(
                "incomplete: no payslip yet",
                f"{view.month} has its costs without its income: its column is greyed, and "
                + (
                    f"the year stops at {view.year_to}."
                    if view.year_to != view.month
                    else "its saving is not meaningful."
                ),
            ),
        ]
    controls: list[ft.Control] = [
        ft.Row(
            [
                ft.Column(
                    [
                        note(f"After-tax income, {year_label}"),
                        ft.Text(format_chf(income), size=HERO, weight=ft.FontWeight.W_600),
                    ],
                    spacing=0,
                ),
                ft.Row(top_right, spacing=6),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.START,
        )
    ]
    parts = {
        "spending": year.spending_minor,
        "saving": year.saving_minor,
        "investment": year.investment_minor,
    }
    if income > 0 and all(v >= 0 for v in parts.values()) and sum(parts.values()):
        controls.append(
            ft.Container(
                ft.Row(
                    [
                        ft.Container(
                            bgcolor=ROLE_COLORS[role], height=14, expand=max(1, round(1000 * v))
                        )
                        for role, v in ((r, parts[r] / income) for r, _ in ROLES)
                        if v > 0
                    ],
                    spacing=2,
                ),
                border_radius=4,
                clip_behavior=ft.ClipBehavior.HARD_EDGE,
                margin=ft.Margin.symmetric(vertical=8),
            )
        )
    legend: list[ft.Control] = []
    for role, label in ROLES:
        rate = year.rate(role)
        legend.append(
            ft.Column(
                [
                    ft.Row(
                        [
                            dot(ROLE_COLORS[role]),
                            ft.Text(label, size=13),
                            ft.Text(
                                "–" if rate is None else f"{rate:.1%}",
                                size=13,
                                weight=ft.FontWeight.W_600,
                            ),
                        ],
                        spacing=6,
                    ),
                    note(f"{format_chf(parts[role])} · {ROLE_WORDS[role]}"),
                ],
                spacing=0,
                expand=1,
            )
        )
    controls.append(ft.Row(legend, spacing=8))
    month = view.month_statement
    if not view.incomplete and view.year_to != Month(view.month.year, 1):
        rates = [month.rate(role) for role, _ in ROLES]
        if all(r is not None for r in rates):
            controls.append(
                note(
                    f"{view.month} alone: "
                    + " · ".join(
                        f"{label.lower()} {r:.1%}"
                        for (_, label), r in zip(ROLES, rates, strict=True)
                    )
                )
            )
    return tile_box(ft.Column(controls, spacing=4), width=TABLE_W, margin=ft.Margin.only(bottom=6))


def _card_row(label: str, values: list[str], bold: bool = False, muted: bool = False) -> ft.Control:
    return ft.Row(
        [
            text_cell(label, CARD_LABEL_W, bold=bold, muted=muted, size=12 if muted else 13),
            *(money_cell(v, COL_W, bold=bold, muted=muted) for v in values),
        ],
        spacing=ROW_SPACING,
    )


def _check_card(view: CashFlowView) -> ft.Control | None:
    """The statement's saving against the balance sheets, and what is not explained."""
    checks = [view.month_check, view.year_check]
    if all(c is None for c in checks):
        return None

    def cells(value) -> list[str]:
        return ["–" if c is None else format_chf(value(c)) for c in checks]

    windows = [
        f"{label}: balance sheets of {c.start} and {c.end}"
        for label, c in (("Month", view.month_check), ("Year", view.year_check))
        if c is not None
    ]
    rows: list[ft.Control] = [
        _card_row("Saving in the statement", cells(lambda c: c.saving_minor)),
        _card_row("Kept in cash and savings, less the cards", cells(lambda c: c.kept_minor)),
        _card_row("Not explained", cells(lambda c: c.not_explained_minor), bold=True),
    ]
    year = view.year_check
    income = view.year_statement.after_tax_income_minor
    if year is not None and income > 0 and abs(year.not_explained_minor) > 0.05 * income:
        rows.append(
            warning(
                f"The year's gap is {abs(year.not_explained_minor) / income:.0%} of after-tax "
                "income: the split between saving and investment is not reliable until the "
                "missing transfers are recorded (Investments: trades; Cash flow: standing "
                "orders)."
            )
        )
    return card(
        "Check against the balance sheets",
        rows,
        TABLE_W,
        "; ".join(windows) + ".\n\nNot explained above 0: money left cash and savings "
        "without being recorded: a transfer to an investment account not entered as a "
        "trade or a standing order, or spending the app does not see (another card, a "
        "current account, cash). Below 0: money came in without being recorded.\n\nThe "
        "balance sheets are taken mid-month, so one month is off by a few days of flows; "
        "read the year.",
    )


def _contingent_card(view: CashFlowView) -> ft.Control | None:
    """Matching shares granted, and those not vested yet: not counted until they vest."""
    granted = [view.granted_month, view.granted_year]
    rows: list[ft.Control] = []
    if any(g is not None and g.quantity for g in granted):
        rows.append(
            _card_row(
                "Matching shares granted (after tax)",
                ["–" if g is None or not g.quantity else format_chf(g.net_minor) for g in granted],
            )
        )
        rows.append(
            _card_row(
                "notional shares",
                ["–" if g is None or not g.quantity else f"{g.quantity:.3f}" for g in granted],
                muted=True,
            )
        )
        if view.granted_month is not None and view.granted_month.quantity:
            vests = ", ".join(str(d) for d in view.granted_month.vest_dates)
            rows.append(note(f"This month's grant vests on {vests} if you are still employed."))
    if view.unvested is not None:
        u = view.unvested
        rows.append(
            note(
                f"Not vested yet: about {format_chf(u.net_minor)} after tax "
                f"({format_chf(u.gross_minor)} before) at the latest price; the first vest on "
                f"{u.first_vest}."
            )
        )
    if not rows:
        return None
    return card(
        "Contingent, not counted",
        rows,
        TABLE_W,
        "Matching shares are valued at the grant-day price, less the tax usually withheld in "
        "shares. They count as income and investment in the month they vest, if you are "
        "still employed.",
    )


HOW = (
    "What was earned, and what it went to: spending (living), saving (safety: kept in cash "
    "and savings accounts) and investment (future freedom: everything else, with the pension, "
    "the equity plan and the SCPI loan principal). The employer's pension contribution and "
    "vested matching shares are income and investment.\n\n"
    "Inputs: the payslips, the SCPI distributions entered here, the SC card's statements "
    "(discretionary spending; money into the card is ignored) and the fixed costs below (rent, "
    "insurance, bills, subscriptions, income tax, standing orders, placed by the account they "
    "are paid into), the employer's pension contribution (Forecast) and the matching shares "
    "delivered (Equity plan). The SCPI loan comes from its schedule at the latest EUR/CHF "
    "rate, investment buys and sales from the trades recorded on Investments. The rules: "
    "docs/cash_flow.md."
)


def cash_flow_section(ctx: AppContext, view: CashFlowView) -> list[ft.Control]:
    year = view.month.year
    year_label = f"{year} to date"
    if view.year_to != view.month:
        year_label = f"Jan to {calendar.month_abbr[view.year_to.number]} {year}"
    controls: list[ft.Control] = [summary_tile(view, year_label)]
    gaps = []
    if view.year_inputs.payslip_count < view.year_months:
        gaps.append(
            f"{view.year_inputs.payslip_count} payslip(s) for {view.year_months} month(s) this year"
        )
    if gaps:
        controls.append(warning("Missing: " + "; ".join(gaps) + "."))
    if view.revolut_missing:
        sent = sum(amount for _, amount in view.revolut_missing)
        listed = ", ".join(calendar.month_abbr[m.number] for m, _ in view.revolut_missing)
        controls.append(
            warning(
                f"Revolut: {format_chf(sent)} sent there in {year} ({listed}) without a Revolut "
                "statement. What was spent from it is not counted: import the statement on "
                "Transactions."
            )
        )
    unclassified = view.month_inputs.uncategorized_inflow_minor
    if unclassified:
        controls.append(
            warning(
                f"Not counted: {format_chf(unclassified)} of money in without a category this "
                "month. Put it in an income category if it is income."
            )
        )
    controls += statement_table(
        view.month_statement,
        view.year_statement,
        str(view.month),
        year_label,
        view.incomplete,
        ctx.page.update,
    )
    controls += [c for c in (_check_card(view), _contingent_card(view)) if c is not None]
    controls.append(
        ft.Container(
            ft.ExpansionTile(
                title=ft.Text("How this is computed", size=13, color=TEXT_SECONDARY),
                controls=[ft.Container(note(HOW), padding=ft.Padding.only(bottom=8))],
                tile_padding=ft.Padding.symmetric(horizontal=0),
                dense=True,
            ),
            width=TABLE_W,
        )
    )
    return controls


async def pick_payslips(ctx: AppContext) -> None:
    await import_files(
        ctx,
        "UBS payslips (PDF)",
        ["pdf"],
        lambda paths: payslips_dialog(ctx, paths),
        True,
        start_in=PAYSLIPS,
    )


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
            from_minor(parse_amount(amount.value or "", allow_negative=False)),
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
