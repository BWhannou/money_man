"""Investments screen: positions per account, allocation versus target, reconciliation."""

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import flet as ft

from ..cli import format_investments_preview, format_price_fetch
from ..config import default_workbook_path
from ..data.investments_import import read_investments
from ..data.market_prices import Fetch, stage_prices, yahoo_quote
from ..engine.portfolio import AccountPortfolio, PositionRow
from ..services.forecast import record_forecast_run
from ..services.investments import account_portfolios
from .forms import parse_amount, parse_date
from .overview import GRID, SERIES, TEXT_SECONDARY, tile
from .overview_model import format_chf
from .portfolio_charts import portfolio_charts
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


def balance_button(ctx: AppContext, account_id: str, amount_minor: int, name: str) -> ft.Control:
    """Record a computed value as today's balance of the account. One snapshot per month:
    a snapshot of this month on another day moves to today (after a backup), its other
    balances kept."""
    day = date.today()
    month_day = ctx.read(lambda r: r.month_snapshot_day(day))
    moves = month_day != day and month_day.isoformat()[:7] == day.isoformat()[:7]

    def write(r) -> bool:
        r.set_balance(day, account_id, amount_minor)
        record_forecast_run(r, only_existing=True)  # keep the month's run in step
        return True

    return ft.TextButton(
        content=f"Set the balance of {day} to {format_chf(amount_minor)}",
        icon=ft.Icons.SYNC,
        tooltip=f"Replaces the snapshot of {month_day} (backed up first); its other balances "
        "are kept"
        if moves
        else None,
        on_click=lambda _: ctx.change(
            write,
            f"{name} updated on the balance sheet"
            + (f" (the snapshot of {month_day} moved to {day})." if moves else "."),
        ),
    )


def investments_page(ctx: AppContext) -> list[ft.Control]:
    portfolios, accounts = ctx.read(lambda r: (account_portfolios(r), r.list_accounts()))
    names = {a.id: a.name for a in accounts}
    controls: list[ft.Control] = [
        heading("Investments"),
        note(
            "Positions valued at their latest price in CHF. The total is compared with the "
            "account's balance on the balance sheet; fetch prices, then set the balance."
        ),
        ft.Row(
            [
                ft.FilledButton(
                    content="Import from workbook",
                    icon=ft.Icons.UPLOAD_FILE,
                    on_click=lambda _: import_dialog(ctx),
                ),
                ft.FilledButton(
                    content="Fetch prices (Yahoo)",
                    icon=ft.Icons.CLOUD_DOWNLOAD,
                    on_click=lambda _: fetch_prices_dialog(ctx),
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
    actions: list[ft.Control] = []
    if not portfolio.reconciled:
        actions.append(balance_button(ctx, portfolio.account_id, portfolio.value_minor, name))
    if portfolio.missing_prices:
        controls.append(note(f"No price yet for {', '.join(portfolio.missing_prices)}."))
    controls.append(ft.Row(actions, spacing=12))
    controls.extend(portfolio_charts(ctx, portfolio))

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
                money_cell("Price (quoted)", 120, bold=True),
                money_cell("Price (CHF)", 100, bold=True),
                money_cell("Value (CHF)", 120, bold=True),
                money_cell("Gain (CHF)", 120, bold=True),
                money_cell("Target", 70, bold=True),
            ]
        )
    )
    for position in portfolio.positions:
        controls.append(_position(ctx, position, accounts))
    return controls


def quoted_price(p: PositionRow) -> str:
    """The price as quoted, with its currency (CHF when only the CHF price is known)."""
    if p.quote_price is not None and p.quote_currency:
        return f"{p.quote_price:,.2f} {p.quote_currency}".replace(",", "'")
    return "-" if p.price is None else f"{p.price:,.2f} CHF".replace(",", "'")


def _position(ctx: AppContext, p: PositionRow, accounts: list) -> ft.Control:
    return ft.Row(
        [
            ft.Text(p.instrument_id, width=80, size=13),
            ft.Text(p.name, width=250, size=12, no_wrap=True, tooltip=p.name),
            money_cell(f"{p.quantity.normalize():f}", 80),
            ft.Container(
                ft.Text(
                    quoted_price(p),
                    text_align=ft.TextAlign.RIGHT,
                    tooltip=f"close of {p.price_date}" if p.price_date else None,
                ),
                width=120,
                alignment=ft.Alignment.CENTER_RIGHT,
            ),
            money_cell(
                "-" if p.price is None else f"{p.price:.2f}",
                100,
                muted=True,
            ),
            money_cell(format_chf(p.value_minor), 120),
            money_cell(format_chf(p.gain_minor, signed=True), 120, muted=True),
            money_cell(_pct(p.target_weight, 0) if p.target_weight else "", 70, muted=True),
            ft.TextButton(content="Buy", on_click=lambda _: buy_dialog(ctx, p)),
            ft.TextButton(
                content="Sell", on_click=lambda _: sell_dialog(ctx, p), disabled=not p.quantity
            ),
            ft.IconButton(
                icon=ft.Icons.EDIT,
                tooltip="Edit position",
                on_click=lambda _: position_dialog(ctx, p, accounts),
            ),
        ],
        spacing=8,
    )


NO_TRANSFER = "none"


def _other_account(ctx: AppContext, p: PositionRow, label: str) -> ft.Dropdown:
    """The account the money came from or went to; its transfer is recorded with the trade,
    so the flows screen does not count the money as spending or income."""
    accounts = [
        a for a in ctx.read(lambda r: r.list_accounts()) if a.active and a.id != p.account_id
    ]
    options = [(a.id, a.name) for a in accounts if a.side.value == "asset"]
    return dropdown(label, [(NO_TRANSFER, "Not from or to my accounts"), *options], NO_TRANSFER)


def _chosen(field: ft.Dropdown) -> str | None:
    return None if (field.value or NO_TRANSFER) == NO_TRANSFER else field.value


def buy_dialog(ctx: AppContext, p: PositionRow) -> None:
    day = text_field("Trade date", date.today().isoformat(), helper="YYYY-MM-DD")
    source = _other_account(ctx, p, "Paid from")
    units = text_field("Units bought", autofocus=True)
    cost = text_field(
        "Cost (CHF, fees included)",
        helper="The money put in: added to the cost basis and recorded as money in",
    )
    hint = (
        f"Latest price: {quoted_price(p)} = CHF {p.price:.2f} per unit (close of {p.price_date})."
        if p.price is not None
        else "No price yet."
    )

    def save() -> bool:
        when = parse_date(day.value or "")
        bought = parse_decimal(units.value or "", "number of units")
        cost_minor = parse_amount(cost.value or "", allow_negative=False)
        return (
            ctx.change(
                lambda r: r.buy_units(p.id, bought, cost_minor, when, _chosen(source)) or True,
                f"Bought {bought.normalize():f} {p.instrument_id} for "
                f"{format_chf(cost_minor)} on {when}. Then set the balance.",
            )
            is not None
        )

    ctx.form(
        f"Buy {p.instrument_id}",
        [
            note(f"{p.name}: {p.quantity.normalize():f} units held. {hint}"),
            day,
            units,
            cost,
            source,
            note("The transfer from the paying account is recorded with the buy."),
        ],
        save,
    )


def sell_dialog(ctx: AppContext, p: PositionRow) -> None:
    day = text_field("Trade date", date.today().isoformat(), helper="YYYY-MM-DD")
    target = _other_account(ctx, p, "Proceeds paid into")
    units = text_field("Units sold", autofocus=True)
    proceeds = text_field(
        "Proceeds (CHF, after fees)",
        helper="The money taken out: recorded as money out of the account",
    )

    def save() -> bool:
        when = parse_date(day.value or "")
        sold = parse_decimal(units.value or "", "number of units")
        received = parse_amount(proceeds.value or "", allow_negative=False)

        def message(removed: int) -> str:
            gain = format_chf(received - removed, signed=True)
            return (
                f"Sold {sold.normalize():f} {p.instrument_id} for {format_chf(received)} on "
                f"{when}: cost basis {format_chf(removed)} removed, realized {gain}. Then set "
                "the balance."
            )

        def apply(r) -> int:
            return r.sell_units(p.id, sold, received, when, _chosen(target))

        return ctx.change(apply, message) is not None

    ctx.form(
        f"Sell {p.instrument_id}",
        [
            note(
                f"{p.name}: {p.quantity.normalize():f} units held, cost basis "
                f"{format_chf(p.cost_basis_minor)}. The cost basis falls in proportion "
                "(average cost)."
            ),
            day,
            units,
            proceeds,
            target,
            note("The transfer into the receiving account is recorded with the sale."),
        ],
        save,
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

    def save() -> bool:
        units = parse_decimal(quantity.value or "0", "number of units")
        cost_minor = parse_amount(cost.value or "0", allow_negative=False)
        weight = (
            parse_decimal(target.value or "", "target weight") / 100
            if (target.value or "").strip()
            else None
        )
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
            [
                account,
                ticker,
                name,
                asset_class,
                quantity,
                cost,
                target,
                note("The price comes from Yahoo: fetch prices after adding a position."),
            ],
            save,
            extra,
        )
    )


def fetch_prices_dialog(ctx: AppContext, fetch: Fetch = yahoo_quote) -> None:
    """Fetch the latest prices, preview them in CHF, save on confirmation."""
    instruments = ctx.read(lambda r: r.price_instruments())
    if not instruments:
        ctx.notify("No instrument to price: add positions first.", error=True)
        return
    ctx.notify(f"Fetching {len(instruments)} prices from Yahoo Finance...")
    fetched = stage_prices(instruments, fetch)
    if not fetched.updates:
        ctx.notify("No price found: check the internet connection.", error=True)
        return
    corrections = text_field(
        "Symbol corrections (optional)",
        helper="ID=SYMBOL, comma-separated, e.g. NUCL=NUCL.SW; saved, then fetched again",
    )

    def refetch(_: Any) -> None:
        pairs = [part.partition("=") for part in (corrections.value or "").split(",")]
        pairs = [(i.strip().upper(), sym.strip()) for i, _, sym in pairs if i.strip()]
        if not pairs or any(not sym for _, sym in pairs):
            ctx.notify("Enter corrections as ID=SYMBOL.", error=True)
            return

        def apply(r) -> bool:
            for instrument_id, symbol in pairs:
                r.set_quote_symbol(instrument_id, symbol)
            return True

        ctx.close(form)
        if ctx.change(apply) is not None:
            fetch_prices_dialog(ctx, fetch)

    def save() -> bool:
        return (
            ctx.change(
                lambda r: r.commit_prices(fetched.updates),
                lambda n: (
                    f"{n} price(s) saved. Set the balances on the Balance sheet "
                    "(Monthly update) or below."
                ),
            )
            is not None
        )

    form = ctx.form(
        "Prices from Yahoo Finance",
        [
            ft.Text(format_price_fetch(fetched), font_family="Consolas", size=11, selectable=True),
            note(
                "Only the ticker symbols are sent to Yahoo. Prices are the latest close, "
                "converted to CHF at Yahoo's rate; check the names before saving."
            ),
            corrections,
        ],
        save,
        [ft.TextButton(content="Fetch again", icon=ft.Icons.REFRESH, on_click=refetch)],
    )
    if isinstance(form.content, ft.Column):
        form.content.width = 900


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
