"""Real estate screen: a holding valued from its unit value and haircut, the loan that finances
it (amortization schedule), the equity in the operation, and the balance-sheet check."""

from datetime import date
from decimal import Decimal

import flet as ft

from ..cli import format_real_estate_preview
from ..config import default_workbook_path
from ..data.real_estate_import import read_real_estate
from ..engine.loan import LoanTerms, yearly
from ..engine.real_estate import Holding, Loan
from ..services.real_estate import RealEstateView, real_estate_summary
from .charts import CATEGORICAL, GRID, legend, line_chart, section, stack, stacked_bar_chart
from .forms import parse_date
from .investments_page import parse_decimal
from .overview import TEXT_SECONDARY, tile
from .overview_model import format_chf
from .shell import AppContext, dropdown, heading, money_cell, note, subheading, text_field

INTEREST = CATEGORICAL[1]  # orange
PRINCIPAL = CATEGORICAL[0]  # blue


def _money(amount: Decimal | None, currency: str) -> str:
    if amount is None:
        return "-"
    sign = "-" if amount < 0 else ""
    return f"{sign}{currency} {abs(amount):,.2f}".replace(",", "'")


def _pct(value: Decimal | None) -> str:
    return "-" if value is None else f"{value * 100:.1f} %"


def real_estate_page(ctx: AppContext) -> list[ft.Control]:
    views = ctx.read(lambda r: real_estate_summary(r))
    controls: list[ft.Control] = [
        heading("Real estate"),
        note(
            "A holding valued as units x unit value (SCPI: the withdrawal value) less a "
            "liquidity haircut, converted to CHF; the loan that finances it is followed month "
            "by month from its terms."
        ),
        ft.Row(
            [
                ft.FilledButton(
                    content="Import from workbook",
                    icon=ft.Icons.UPLOAD_FILE,
                    on_click=lambda _: import_dialog(ctx),
                ),
                ft.OutlinedButton(
                    content="Add a holding",
                    icon=ft.Icons.ADD,
                    on_click=lambda _: holding_dialog(ctx, None),
                ),
            ],
            spacing=12,
            wrap=True,
        ),
    ]
    if not views:
        controls.append(
            note(
                "No holding yet: import the SCPI and its loan from the workbook (Balance sheet "
                "and Amortization sheets), or add a holding."
            )
        )
        return controls
    for view in views:
        controls += _operation(ctx, view)
    return controls


def _operation(ctx: AppContext, view: RealEstateView) -> list[ft.Control]:
    op = view.operation
    h = op.holding
    cur = h.currency
    rate_text = (
        f"at {cur}/CHF {op.rate} ({op.rate_date})"
        if op.rate is not None and cur != "CHF"
        else ("no exchange rate yet" if cur != "CHF" else "")
    )
    controls: list[ft.Control] = [ft.Divider(color=GRID), subheading(h.name)]
    haircut_cost = h.gross_value - h.value
    tiles = [
        tile(
            "Value after haircut",
            format_chf(op.value_chf_minor) if op.value_chf_minor is not None else "-",
            f"{_money(h.value, cur)} {rate_text}".strip(),
        ),
        tile(
            "Withdrawal value",
            _money(h.gross_value, cur),
            f"{h.units:,} units x {_money(h.unit_value, cur)}".replace(",", "'"),
        ),
        tile("Haircut", _money(-haircut_cost, cur), f"{_pct(h.haircut)} for illiquidity"),
    ]
    if op.unrealized is not None and h.purchase_cost is not None:
        tiles.append(
            tile(
                "Since purchase",
                _money(op.unrealized, cur),
                f"cost {_money(h.purchase_cost, cur)}"
                + (f" ({h.purchase_date})" if h.purchase_date else ""),
            )
        )
    controls.append(ft.Row(tiles, wrap=True, spacing=12))

    s = op.loan_status
    if op.loan is not None and s is not None:
        lc = op.loan.currency
        months_left = len(op.loan_rows) - s.months_paid
        controls.append(
            ft.Row(
                [
                    tile(
                        "Loan balance",
                        format_chf(op.loan_chf_minor) if op.loan_chf_minor is not None else "-",
                        f"{_money(s.balance, lc)} in {s.on:%b %Y}",
                    ),
                    tile(
                        "Equity in the operation",
                        _money(op.equity, cur),
                        "value after haircut - loan",
                    ),
                    tile("Loan to value", _pct(op.loan_to_value), "loan / value after haircut"),
                    tile(
                        "Monthly payment",
                        _money(s.monthly_payment + op.loan.terms.monthly_insurance, lc),
                        f"{_money(s.monthly_payment, lc)} + insurance "
                        f"{_money(op.loan.terms.monthly_insurance, lc)}",
                    ),
                    tile(
                        "Paid off",
                        f"{s.payoff_date:%b %Y}",
                        f"{months_left} months left of {len(op.loan_rows)}",
                    ),
                ],
                wrap=True,
                spacing=12,
            )
        )
    controls += _balance_check(ctx, view)
    controls.append(
        ft.Row(
            [
                ft.OutlinedButton(
                    content="Edit holding",
                    icon=ft.Icons.EDIT,
                    on_click=lambda _: holding_dialog(ctx, h),
                ),
                ft.OutlinedButton(
                    content="Edit loan" if op.loan else "Add a loan",
                    icon=ft.Icons.REQUEST_QUOTE,
                    on_click=lambda _: loan_dialog(ctx, h, op.loan),
                    disabled=h.loan_account_id is None,
                    tooltip=None if h.loan_account_id else "Choose the loan account in the holding",
                ),
                ft.OutlinedButton(
                    content=f"{cur}/CHF rate",
                    icon=ft.Icons.CURRENCY_EXCHANGE,
                    on_click=lambda _: rate_dialog(ctx, cur, op.rate),
                    disabled=cur == "CHF",
                ),
            ],
            spacing=12,
            wrap=True,
        )
    )
    if op.loan is not None and s is not None:
        controls += _loan_section(view)
    return controls


def _balance_check(ctx: AppContext, view: RealEstateView) -> list[ft.Control]:
    op = view.operation
    lines: list[ft.Control] = []
    updates: list[tuple[str, int]] = []
    checks = [
        (op.holding.name, op.holding.account_id, op.value_chf_minor, view.asset_balance),
        (
            view.loan_name,
            op.loan.account_id if op.loan else None,
            op.loan_chf_minor,
            view.loan_balance,
        ),
    ]
    for name, account_id, computed, balance in checks:
        if account_id is None or computed is None:
            continue
        if balance is None:
            lines.append(note(f"{name}: not on the balance sheet yet ({format_chf(computed)})."))
            updates.append((account_id, computed))
        elif balance[0] != computed:
            lines.append(
                note(
                    f"{name}: the balance sheet shows {format_chf(balance[0])} on {balance[1]}; "
                    f"computed today {format_chf(computed)} "
                    f"({format_chf(computed - balance[0], signed=True)})."
                )
            )
            updates.append((account_id, computed))
    if updates:
        day = date.today()

        def sync(r) -> bool:
            for account_id, amount in updates:
                r.set_balance(day, account_id, amount)
            return True

        lines.append(
            ft.TextButton(
                content=f"Set the balances of {day} to these values",
                icon=ft.Icons.SYNC,
                on_click=lambda _: ctx.change(sync, "Balance sheet updated."),
            )
        )
    elif op.value_chf_minor is not None:
        lines.append(note("The balance sheet matches these values."))
    return lines


def _loan_section(view: RealEstateView) -> list[ft.Control]:
    op = view.operation
    s = op.loan_status
    loan = op.loan
    assert s is not None and loan is not None
    lc = loan.currency
    controls: list[ft.Control] = []
    controls += section(
        "Loan",
        f"{_money(loan.terms.principal, lc)} at {_pct(loan.terms.annual_rate)} from "
        f"{loan.terms.start_date}, {loan.terms.term_months} months of which "
        f"{loan.terms.deferral_months} deferred (interest capitalized).",
    )
    total_cost = s.total_interest + s.total_insurance
    controls.append(
        ft.Row(
            [
                tile(
                    "Interest paid so far",
                    _money(s.interest_paid, lc),
                    f"+ {_money(s.capitalized_interest, lc)} capitalized",
                ),
                tile("Principal repaid", _money(s.principal_repaid, lc), f"{s.months_paid} months"),
                tile("Insurance paid", _money(s.insurance_paid, lc), "does not reduce the loan"),
                tile(
                    "Still to pay",
                    _money(s.balance + s.remaining_interest + s.remaining_insurance, lc),
                    f"of which interest {_money(s.remaining_interest, lc)}",
                ),
                tile("Cost of the credit", _money(total_cost, lc), "interest + insurance, total"),
            ],
            wrap=True,
            spacing=12,
        )
    )

    years = yearly(list(op.loan_rows))
    value = op.holding.value if op.holding.currency == lc else None
    first = years[0][0]
    balance_points = [
        (float(y), float(closing), f"end {y}: {_money(closing, lc)}")
        for y, _, _, _, closing in years
    ]
    series = [("Loan balance", balance_points, PRINCIPAL, False)]
    if value is not None:
        series.append(
            (
                "Value after haircut today",
                [
                    (float(first), float(value), f"value today {_money(value, lc)}"),
                    (float(years[-1][0]), float(value), f"value today {_money(value, lc)}"),
                ],
                CATEGORICAL[5],
                True,
            )
        )
    crossing = next((y for y, _, _, _, closing in years if value and closing <= value), None)
    controls += section(
        "Loan balance at the end of each year",
        "Against the holding's value today (dashed)"
        + (
            f": the loan falls below it in {crossing}, when the equity turns positive at "
            "today's value."
            if crossing and value is not None and value < s.balance
            else "."
        ),
    )
    labels = {float(y): str(y) for y, *_ in years if y % 5 == 0 or y == first}
    controls.append(
        ft.Container(line_chart(series, labels), padding=ft.Padding.only(right=16, top=8))
    )
    controls.append(
        legend(
            [("Loan balance", PRINCIPAL, "")]
            + ([("Value after haircut today", CATEGORICAL[5], _money(value, lc))] if value else [])
        )
    )

    controls += section(
        "Payments per year",
        "Principal repaid and interest (capitalized interest included in the deferral years).",
    )
    columns = []
    bottom: dict[int, str] = {}
    for index, (y, interest, principal, insurance, closing) in enumerate(years):
        if y % 5 == 0 or index == 0:
            bottom[index] = str(y)
        columns.append(
            (
                str(y),
                stack(
                    [
                        ("principal", float(principal), PRINCIPAL),
                        ("interest", float(interest), INTEREST),
                    ]
                ),
                f"{y}\nPrincipal {_money(principal, lc)}\nInterest {_money(interest, lc)}\n"
                f"Insurance {_money(insurance, lc)}\nBalance at year end {_money(closing, lc)}",
            )
        )
    high = max(float(i + p) for _, i, p, _, _ in years)
    controls.append(
        ft.Container(
            stacked_bar_chart(columns, 0.0, high, bottom, bar_width=14, height=220),
            padding=ft.Padding.only(right=16, top=8),
        )
    )
    controls.append(legend([("Principal", PRINCIPAL, ""), ("Interest", INTEREST, "")]))

    controls.append(
        ft.Row(
            [
                ft.Text("Year", width=60, weight=ft.FontWeight.W_600, size=12),
                money_cell("Interest", 120, bold=True),
                money_cell("Principal", 120, bold=True),
                money_cell("Insurance", 110, bold=True),
                money_cell("Balance at year end", 160, bold=True),
            ],
            spacing=4,
        )
    )
    this_year = s.on.year
    for y, interest, principal, insurance, closing in years:
        controls.append(
            ft.Row(
                [
                    ft.Text(
                        str(y),
                        width=60,
                        size=12,
                        weight=ft.FontWeight.W_600 if y == this_year else None,
                    ),
                    money_cell(_money(interest, lc), 120),
                    money_cell(_money(principal, lc), 120),
                    money_cell(_money(insurance, lc), 110, muted=True),
                    money_cell(_money(closing, lc), 160),
                ],
                spacing=4,
            )
        )
    controls.append(
        ft.Text(
            "Amounts in the loan's currency; the CHF value on the balance sheet uses the "
            "latest exchange rate.",
            size=12,
            color=TEXT_SECONDARY,
        )
    )
    return controls


# --- Dialogs ---------------------------------------------------------------------------------


def holding_dialog(ctx: AppContext, holding: Holding | None) -> None:
    accounts = [a for a in ctx.read(lambda r: r.list_accounts()) if a.active]
    assets = [(a.id, a.name) for a in accounts if a.side.value == "asset"]
    debts = [("", "(no loan)")] + [(a.id, a.name) for a in accounts if a.side.value == "liability"]
    if not assets:
        ctx.notify("Add an asset account first.", error=True)
        return
    guess = (
        holding.account_id
        if holding
        else next((a.id for a in accounts if a.account_type == "real_estate"), assets[0][0])
    )
    account = dropdown("Account", assets, guess)
    name = text_field("Name", holding.name if holding else "", autofocus=True)
    units = text_field("Units", str(holding.units) if holding else "")
    unit_value = text_field(
        "Unit value (withdrawal value)", str(holding.unit_value) if holding else ""
    )
    currency = text_field("Currency", holding.currency if holding else "EUR", width=120)
    haircut = text_field(
        "Haircut (%)", f"{holding.haircut * 100:.2f}" if holding else "0", width=160
    )
    purchase = text_field(
        "Purchase price per unit (optional)",
        str(holding.purchase_unit_price) if holding and holding.purchase_unit_price else "",
    )
    purchased = text_field(
        "Purchase date (optional)",
        holding.purchase_date.isoformat() if holding and holding.purchase_date else "",
        helper="YYYY-MM-DD",
    )
    loan = dropdown(
        "Financed by", debts, holding.loan_account_id if holding and holding.loan_account_id else ""
    )

    def save() -> bool:
        percent = parse_decimal(haircut.value or "0", "haircut")
        if not 0 <= percent < 100:
            raise ValueError("The haircut is a percentage between 0 and 100.")
        new = Holding(
            account_id=account.value or "",
            name=(name.value or "").strip() or "Holding",
            units=parse_decimal(units.value or "", "number of units"),
            unit_value=parse_decimal(unit_value.value or "", "unit value"),
            currency=(currency.value or "CHF").strip().upper()[:3],
            haircut=percent / 100,
            value_date=date.today(),
            purchase_unit_price=parse_decimal(purchase.value, "purchase price")
            if (purchase.value or "").strip()
            else None,
            purchase_date=parse_date(purchased.value) if (purchased.value or "").strip() else None,
            loan_account_id=loan.value or None,
        )
        return ctx.change(lambda r: r.save_holding(new) or True, f"{new.name} saved.") is not None

    ctx.form(
        "Real-estate holding",
        [
            account,
            name,
            ft.Row([units, unit_value]),
            ft.Row([currency, haircut]),
            ft.Row([purchase, purchased]),
            loan,
        ],
        save,
    )


def loan_dialog(ctx: AppContext, holding: Holding, loan: Loan | None) -> None:
    t = loan.terms if loan else None
    principal = text_field("Loan amount", str(t.principal) if t else "", autofocus=True)
    rate = text_field(
        "Annual rate (%)", f"{t.annual_rate * 100:.3f}".rstrip("0").rstrip(".") if t else ""
    )
    term = text_field("Term (months, deferral included)", str(t.term_months) if t else "")
    deferral = text_field("Deferral (months)", str(t.deferral_months) if t else "0")
    start = text_field(
        "First month",
        t.start_date.isoformat() if t else date.today().isoformat(),
        helper="YYYY-MM-DD",
    )
    insurance = text_field("Monthly insurance", str(t.monthly_insurance) if t else "0")
    currency = text_field("Currency", loan.currency if loan else holding.currency, width=120)

    def save() -> bool:
        if (
            not (term.value or "").strip().isdigit()
            or not (deferral.value or "0").strip().isdigit()
        ):
            raise ValueError("Term and deferral are whole numbers of months.")
        new = Loan(
            account_id=holding.loan_account_id or "",
            currency=(currency.value or "CHF").strip().upper()[:3],
            terms=LoanTerms(
                principal=parse_decimal(principal.value or "", "loan amount"),
                annual_rate=parse_decimal(rate.value or "", "rate") / 100,
                term_months=int(term.value or "0"),
                deferral_months=int(deferral.value or "0"),
                start_date=parse_date(start.value or ""),
                monthly_insurance=parse_decimal(insurance.value or "0", "insurance"),
            ),
        )
        return ctx.change(lambda r: r.save_loan(new) or True, "Loan saved.") is not None

    ctx.form(
        "Loan terms",
        [principal, rate, ft.Row([term, deferral]), start, ft.Row([insurance, currency])],
        save,
    )


def rate_dialog(ctx: AppContext, currency: str, current: Decimal | None) -> None:
    day = text_field("Date", date.today().isoformat(), helper="YYYY-MM-DD")
    rate = text_field(f"CHF per 1 {currency}", str(current) if current else "", autofocus=True)

    def save() -> bool:
        when = parse_date(day.value or "")
        value = parse_decimal(rate.value or "", "exchange rate")
        return (
            ctx.change(
                lambda r: r.set_fx_rate(currency, when, value) or True,
                f"{currency}/CHF saved for {when}.",
            )
            is not None
        )

    ctx.form(f"{currency}/CHF exchange rate", [day, rate], save)


def import_dialog(ctx: AppContext) -> None:
    path = default_workbook_path()
    today = date.today()
    try:
        staged = read_real_estate(path, today)
    except (OSError, ValueError) as error:
        ctx.notify(str(error), error=True)
        return
    accounts = [a for a in ctx.read(lambda r: r.list_accounts()) if a.active]
    by_name = {a.name.lower(): a.id for a in accounts}
    assets = [(a.id, a.name) for a in accounts if a.side.value == "asset"]
    debts = [(a.id, a.name) for a in accounts if a.side.value == "liability"]
    asset = dropdown("Holding account", assets, by_name.get(staged.asset_name.lower()))
    debt = dropdown("Loan account", debts, by_name.get(staged.loan_name.lower()))

    def save() -> bool:
        if staged.errors or staged.terms is None or staged.value is None:
            raise ValueError("The workbook has errors; nothing can be imported.")
        if not asset.value or not debt.value:
            raise ValueError("Choose both accounts.")
        holding = Holding(
            account_id=asset.value,
            name=staged.asset_name or "SCPI",
            units=staged.units,  # type: ignore[arg-type]
            unit_value=staged.unit_value,  # type: ignore[arg-type]
            currency=staged.currency,
            haircut=staged.haircut,  # type: ignore[arg-type]
            value_date=today,
            loan_account_id=debt.value,
        )
        loan = Loan(debt.value, staged.currency, staged.terms)
        rate = (today, staged.rate) if staged.rate is not None else None
        return (
            ctx.change(
                lambda r: r.commit_real_estate(holding, loan, rate) or True,
                "Holding and loan imported (backup made).",
            )
            is not None
        )

    form = ctx.form(
        "Import real estate from the workbook",
        [
            ft.Text(
                format_real_estate_preview(staged, today),
                font_family="Consolas",
                size=11,
                selectable=True,
            ),
            asset,
            debt,
            note(f"From {path.name}. A backup is made first; an existing holding is replaced."),
        ],
        save,
    )
    if isinstance(form.content, ft.Column):
        form.content.width = 680
