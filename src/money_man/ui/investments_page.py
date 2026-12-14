"""Investments screen: positions per account, allocation versus target, reconciliation."""

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import flet as ft

from ..cli import format_investments_preview
from ..config import default_workbook_path
from ..data.investments_import import read_investments
from ..engine.portfolio import AccountPortfolio, PositionRow
from ..services import account_portfolios
from .forms import parse_amount, parse_date
from .overview import GRID, SERIES, TEXT_SECONDARY, tile
from .overview_model import format_chf
from .shell import AppContext, dropdown, heading, money_cell, note, subheading, text_field

WARN = "#b3261e"


def _pct(value: Decimal | None, digits: int = 1) -> str:
    return "-" if value is None else f"{value * 100:.{digits}f} %"


def parse_decimal(text: str, what: str) -> Decimal:
    cleaned = (text or "").replace("'", "").replace(" ", "").replace(",", ".")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        raise ValueError(f"{text!r} is not a valid {what}.") from None


def investments_page(ctx: AppContext) -> list[ft.Control]:
    portfolios, accounts = ctx.read(lambda r: (account_portfolios(r), r.list_accounts()))
    names = {a.id: a.name for a in accounts}
    controls: list[ft.Control] = [
        heading("Investments"),
        note(
            "Positions valued at their latest price in CHF. The total is compared with the "
            "account's balance on the balance sheet; update prices, then set the balance."
        ),
        ft.Row(
            [
                ft.FilledButton(
                    content="Import from workbook",
                    icon=ft.Icons.UPLOAD_FILE,
                    on_click=lambda _: import_dialog(ctx),
                ),
                ft.OutlinedButton(
                    content="Add position",
                    icon=ft.Icons.ADD,
                    on_click=lambda _: position_dialog(ctx, None, accounts),
                ),
            ],
            spacing=12,
        ),
    ]
    if not portfolios:
        controls.append(note("No positions yet."))
    for portfolio in portfolios:
        controls.extend(_portfolio(ctx, portfolio, names.get(portfolio.account_id, "?"), accounts))
    return controls


def _portfolio(
    ctx: AppContext, portfolio: AccountPortfolio, name: str, accounts: list
) -> list[ft.Control]:
    gain = portfolio.value_minor - portfolio.cost_minor
    balance = portfolio.balance_minor
    if balance is None:
        status = "not on the balance sheet yet"
    elif portfolio.reconciled:
        status = f"matches the balance sheet ({portfolio.balance_date})"
    else:
        status = (
            f"balance sheet {format_chf(balance)} on {portfolio.balance_date}: "
            f"difference {format_chf(portfolio.difference_minor or 0, signed=True)}"
        )
    controls: list[ft.Control] = [
        ft.Divider(color=GRID),
        subheading(name),
        ft.Row(
            [
                tile("Positions", format_chf(portfolio.value_minor), status[:48]),
                tile(
                    "Gain on cost",
                    format_chf(gain, signed=True),
                    f"cost {format_chf(portfolio.cost_minor)}",
                ),
                tile(
                    "Expense ratio",
                    _pct(portfolio.weighted_expense_ratio, 2),
                    "weighted by value",
                ),
                tile(
                    "Prices",
                    str(portfolio.oldest_price or "-"),
                    "oldest price date",
                ),
            ],
            spacing=12,
            wrap=True,
        ),
    ]
    actions: list[ft.Control] = [
        ft.OutlinedButton(
            content="Update prices",
            icon=ft.Icons.PRICE_CHANGE,
            on_click=lambda _: prices_dialog(ctx, portfolio),
        )
    ]
    if not portfolio.reconciled:
        day = date.today()
        actions.append(
            ft.TextButton(
                content=f"Set the balance of {day} to {format_chf(portfolio.value_minor)}",
                icon=ft.Icons.SYNC,
                on_click=lambda _: ctx.change(
                    lambda r: (
                        r.set_balance(day, portfolio.account_id, portfolio.value_minor) or True
                    ),
                    f"{name} updated on the balance sheet.",
                ),
            )
        )
    if portfolio.missing_prices:
        controls.append(note(f"No price yet for {', '.join(portfolio.missing_prices)}."))
    controls.append(ft.Row(actions, spacing=12))

    controls.append(ft.Text("Allocation", weight=ft.FontWeight.W_600))
    controls.append(
        ft.Row(
            [
                ft.Text("Asset class", width=180, weight=ft.FontWeight.W_600),
                money_cell("Value", 130, bold=True),
                money_cell("Weight", 80, bold=True),
                money_cell("Target", 80, bold=True),
                ft.Container(width=200),
            ]
        )
    )
    for line in portfolio.allocation():
        controls.append(
            ft.Row(
                [
                    ft.Text(f"   {line.asset_class}", width=180, size=13),
                    money_cell(format_chf(line.value_minor), 130),
                    money_cell(_pct(line.weight, 0), 80),
                    money_cell(_pct(line.target, 0), 80, muted=True),
                    ft.ProgressBar(
                        value=float(line.weight or 0),
                        color=SERIES,
                        bgcolor=GRID,
                        width=200,
                        bar_height=6,
                        border_radius=3,
                    ),
                    ft.Text(
                        ""
                        if line.gap is None or line.target is None
                        else f"{line.gap * 100:+.0f} pts vs target",
                        size=11,
                        color=TEXT_SECONDARY,
                    ),
                ],
                spacing=8,
            )
        )

    controls.append(ft.Text("Positions", weight=ft.FontWeight.W_600))
    controls.append(
        ft.Row(
            [
                ft.Text("Ticker", width=80, weight=ft.FontWeight.W_600),
                ft.Text("Name", width=250, weight=ft.FontWeight.W_600),
                money_cell("Units", 80, bold=True),
                money_cell("Price", 100, bold=True),
                money_cell("Value", 120, bold=True),
                money_cell("Gain", 120, bold=True),
                money_cell("Target", 70, bold=True),
            ]
        )
    )
    for position in portfolio.positions:
        controls.append(_position(ctx, position, accounts))
    return controls


def _position(ctx: AppContext, p: PositionRow, accounts: list) -> ft.Control:
    return ft.Row(
        [
            ft.Text(p.instrument_id, width=80, size=13),
            ft.Text(p.name, width=250, size=12, no_wrap=True, tooltip=p.name),
            money_cell(f"{p.quantity.normalize():f}", 80),
            money_cell(
                "-" if p.price is None else f"{p.price:.2f}",
                100,
                muted=True,
            ),
            money_cell(format_chf(p.value_minor), 120),
            money_cell(format_chf(p.gain_minor, signed=True), 120, muted=True),
            money_cell(_pct(p.target_weight, 0) if p.target_weight else "", 70, muted=True),
            ft.IconButton(
                icon=ft.Icons.EDIT,
                tooltip="Edit position",
                on_click=lambda _: position_dialog(ctx, p, accounts),
            ),
        ],
        spacing=8,
    )


def position_dialog(ctx: AppContext, position: PositionRow | None, accounts: list) -> None:
    active = [(a.id, a.name) for a in accounts if a.active]
    account = dropdown(
        "Account", active, position.account_id if position else (active[0][0] if active else None)
    )
    account.disabled = position is not None
    ticker = text_field("Ticker", position.instrument_id if position else "", autofocus=True)
    ticker.disabled = position is not None
    name = text_field("Name", position.name if position else "")
    asset_class = text_field("Asset class", position.asset_class if position else "")
    quantity = text_field("Units", f"{position.quantity.normalize():f}" if position else "")
    cost = text_field(
        "Cost basis (CHF)", f"{position.cost_basis_minor / 100:.2f}" if position else "0"
    )
    target = text_field(
        "Target weight (%)",
        f"{position.target_weight * 100:.1f}" if position and position.target_weight else "",
        helper="Share of this account's portfolio; empty for none",
    )
    price = text_field("Price today (CHF, optional)")

    def save() -> bool:
        units = parse_decimal(quantity.value or "0", "number of units")
        cost_minor = parse_amount(cost.value or "0", allow_negative=False)
        weight = (
            parse_decimal(target.value or "", "target weight") / 100
            if (target.value or "").strip()
            else None
        )
        quote = parse_decimal(price.value or "", "price") if (price.value or "").strip() else None
        symbol = (ticker.value or "").strip().upper()

        def apply(r) -> bool:
            r.save_position(
                account.value or "",
                symbol,
                units,
                cost_minor,
                asset_class.value or "",
                weight,
                name.value or None,
            )
            if quote is not None:
                r.set_price(symbol, date.today(), quote)
            return True

        return ctx.change(apply, f"{symbol} saved.") is not None

    extra: list[ft.Control] = []
    opened: list[ft.AlertDialog] = []
    if position is not None:

        def delete(_: Any) -> None:
            ctx.close(opened[0])
            ctx.confirm(
                f"Remove {position.instrument_id} from this account?",
                "The position goes; the instrument and its prices stay.",
                lambda: ctx.change(lambda r: r.delete_position(position.id), "Position removed."),
                "Remove",
            )

        extra = [ft.TextButton(content="Remove", icon=ft.Icons.DELETE, on_click=delete)]
    opened.append(
        ctx.form(
            "Position" if position else "New position",
            [account, ticker, name, asset_class, quantity, cost, target, price],
            save,
            extra,
        )
    )


def prices_dialog(ctx: AppContext, portfolio: AccountPortfolio) -> None:
    day = text_field("Date", date.today().isoformat(), helper="YYYY-MM-DD")
    fields: dict[str, ft.TextField] = {}
    rows: list[ft.Control] = [day, note("Prices in CHF per unit. Leave a field to keep it.")]
    for p in portfolio.positions:
        field = text_field(
            f"{p.instrument_id} (last {p.price:.2f} on {p.price_date})"
            if p.price is not None
            else f"{p.instrument_id} (no price)",
            width=320,
        )
        fields[p.instrument_id] = field
        rows.append(field)

    def save() -> bool:
        when = parse_date(day.value or "")
        quotes = {
            symbol: parse_decimal(field.value or "", f"price for {symbol}")
            for symbol, field in fields.items()
            if (field.value or "").strip()
        }
        if not quotes:
            raise ValueError("Enter at least one price.")

        def apply(r) -> bool:
            for symbol, quote in quotes.items():
                r.set_price(symbol, when, quote)
            return True

        return ctx.change(apply, f"{len(quotes)} price(s) saved for {when}.") is not None

    ctx.form("Update prices", rows, save)


def import_dialog(ctx: AppContext) -> None:
    path = default_workbook_path()
    if not path.is_file():
        ctx.notify(f"Workbook not found: {path}", error=True)
        return
    staged = read_investments(path)
    accounts = [a for a in ctx.read(lambda r: r.list_accounts()) if a.active]
    balances = ctx.read(lambda r: {a.id: r.latest_balance_minor(a.id) for a in accounts})
    guess = next((a.id for a in accounts if balances[a.id] == staged.total_minor), None)
    account = dropdown("Into account", [(a.id, a.name) for a in accounts], guess or accounts[0].id)
    when = text_field("Price date", date.today().isoformat(), helper="YYYY-MM-DD")

    def save() -> bool:
        if staged.errors:
            raise ValueError("The Investments sheet has errors; nothing can be imported.")
        day = parse_date(when.value or "")
        chosen = account.value or ""
        result = ctx.change(
            lambda r: r.commit_investments(chosen, staged, day),
            lambda res: f"{res[1]} position(s) imported. Backup: {res[0].split(chr(92))[-1]}",
        )
        return result is not None

    form = ctx.form(
        "Import positions from the Investments sheet",
        [
            ft.Text(
                format_investments_preview(staged),
                font_family="Consolas",
                size=11,
                selectable=True,
            ),
            account,
            when,
            note("Replaces the positions of the chosen account. A backup is made first."),
        ],
        save,
    )
    if isinstance(form.content, ft.Column):
        form.content.width = 760  # the preview table is wider than a normal form
