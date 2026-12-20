"""Investments screen: positions per account, allocation versus target, reconciliation."""

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import flet as ft

from ..cli import format_price_fetch
from ..data.market_prices import (
    Fetch,
    FetchHistory,
    HistoryFetch,
    stage_history,
    stage_prices,
    yahoo_history,
    yahoo_quote,
)
from ..data.portfolio_store import BY_RULE, CASH_ID
from ..engine.portfolio import AccountPortfolio, PositionRow
from ..models.money import amount_text
from ..models.month import month_text
from ..services.balances import latest_balances
from ..services.forecast import record_forecast_run
from ..services.investments import account_portfolios, fund_lines
from .forms import parse_amount, parse_date
from .fund_table import fund_table
from .investment_rules import (
    invest_dialog,
    mix_dialog,
    money_in_mode,
    rule_adds_up,
    rule_dialog,
    rule_label,
)
from .overview import GRID, SERIES, TEXT_SECONDARY, tile
from .overview_model import format_chf
from .pillar3a_dialog import pick_pillar3a_lists
from .portfolio_charts import portfolio_charts
from .shell import AppContext, dropdown, heading, money_cell, note, text_field
from .table_style import badge, header_row, line_row, text_cell
from .ubs_export_dialog import pick_ubs_exports
from .ubs_transactions_dialog import pick_ubs_transactions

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
    moves = month_day != day and month_text(month_day) == month_text(day)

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


INVESTED_TYPES = ("investment", "retirement", "brokerage")
SUMMARY_W = 960


def _accounts_table(
    accounts: list,
    portfolios: list[AccountPortfolio],
    balances: dict,
    exports: dict,
    modes: dict[str, str],
) -> list[ft.Control]:
    """Every investment and pension account: valued from its units (positions x prices) or
    typed on the balance sheet, its rule and its latest UBS export."""
    by_account = {p.account_id: p for p in portfolios}
    widths = (280, 130, 130, 260, 100)
    rows: list[ft.Control] = [
        header_row(
            [
                text_cell("Account", widths[0], muted=True, size=12),
                text_cell("Valued by", widths[1], muted=True, size=12),
                text_cell("Value", widths[2], muted=True, right=True, size=12),
                text_cell("Money put in (rule, %)", widths[3], muted=True, size=12),
                text_cell("UBS export", widths[4], muted=True, size=12),
            ],
            SUMMARY_W,
        )
    ]
    listed = [a for a in accounts if a.active and a.account_type in INVESTED_TYPES]
    total = 0
    for account in sorted(
        listed,
        key=lambda a: (
            -(by_account[a.id].value_minor if a.id in by_account else balances.get(a.id, (0,))[0])
        ),
    ):
        portfolio = by_account.get(account.id)
        computed = portfolio is not None and any(
            p.quantity and p.instrument_id != CASH_ID for p in portfolio.positions
        )
        if portfolio is not None and computed:
            value = portfolio.value_minor
            how: ft.Control = text_cell("units x prices", widths[1], size=12)
            rule = (
                rule_label(portfolio)
                if money_in_mode(portfolio, modes) == BY_RULE
                else "fund by fund"
            )
        else:
            value = balances.get(account.id, (0,))[0]
            how = ft.Container(
                badge("typed", "Typed on the balance sheet: no units known"),
                width=widths[1],
                alignment=ft.Alignment.CENTER_LEFT,
            )
            rule = "-"
        total += value
        export = exports.get(account.id)
        rows.append(
            line_row(
                [
                    text_cell(account.name, widths[0]),
                    how,
                    text_cell(format_chf(value), widths[2], right=True),
                    text_cell(rule, widths[3], muted=rule == "-", size=12),
                    text_cell(str(export) if export else "-", widths[4], muted=not export, size=12),
                ],
                SUMMARY_W,
            )
        )
    rows.append(
        line_row(
            [
                text_cell("Total", widths[0], bold=True),
                text_cell("", widths[1]),
                text_cell(format_chf(total), widths[2], right=True, bold=True),
            ],
            SUMMARY_W,
            subtotal=True,
        )
    )
    return rows


TAB_KEY = "investments_tab"
ALL = "all"
VIEW_KEY = "investments_all_view"
BY_FUND, BY_ACCOUNT = "fund", "account"


def short_name(name: str) -> str:
    return name.removeprefix("Investment for ").strip()


def investments_page(ctx: AppContext) -> list[ft.Control]:
    year = date.today().year
    portfolios, accounts, balances, exports, modes, positions, year_start = ctx.read(
        lambda r: (
            account_portfolios(r),
            r.list_accounts(),
            latest_balances(r),
            r.ubs_export_dates(),
            r.money_in_modes(),
            r.list_positions(),
            r.year_start_prices(year),
        )
    )
    names = {a.id: a.name for a in accounts}
    ordered = sorted(portfolios, key=lambda p: -p.value_minor)
    tabs = [ALL] + [p.account_id for p in ordered]
    chosen = ctx.state.extra.get(TAB_KEY, ALL)
    if chosen not in tabs:
        chosen = ALL

    def pick(e: Any) -> None:
        index = e.control.selected_index
        ctx.state.extra[TAB_KEY] = tabs[index if index is not None else int(e.data)]
        ctx.render()

    tab_labels: list[ft.Control] = [ft.Tab(label="All accounts")]
    tab_labels += [ft.Tab(label=short_name(names.get(p.account_id, "?"))) for p in ordered]
    controls: list[ft.Control] = [
        heading("Investments"),
        note(
            "Positions valued at their latest price in CHF; the total is compared with the "
            "account's balance on the balance sheet. Units come from the UBS positions export "
            "(once a year at least, in December) and from purchases: fund by fund, or split by "
            "the account's allocation rule."
        ),
        ft.Row(
            [
                ft.FilledButton(
                    content="Import UBS export",
                    icon=ft.Icons.UPLOAD_FILE,
                    on_click=lambda _: ctx.page.run_task(pick_ubs_exports, ctx),
                ),
                ft.OutlinedButton(
                    content="Import UBS transactions",
                    icon=ft.Icons.RECEIPT_LONG,
                    tooltip="Once a year: what went into each portfolio, to check the "
                    "year-on-year split",
                    on_click=lambda _: ctx.page.run_task(pick_ubs_transactions, ctx),
                ),
                ft.OutlinedButton(
                    content="Check the 3a (PDF)",
                    icon=ft.Icons.FACT_CHECK,
                    tooltip="Once a year: the UBS 3a accounts' transaction lists check the "
                    "units estimated each month from the standing order",
                    on_click=lambda _: ctx.page.run_task(pick_pillar3a_lists, ctx),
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
            wrap=True,
        ),
        ft.Tabs(
            length=len(tabs),
            selected_index=tabs.index(chosen),
            on_change=pick,
            content=ft.TabBar(
                tabs=tab_labels,
                scrollable=True,
                tab_alignment=ft.TabAlignment.START,
            ),
        ),
    ]
    if chosen == ALL:
        view = ctx.state.extra.get(VIEW_KEY, BY_FUND)

        def switch(e: Any) -> None:
            ctx.state.extra[VIEW_KEY] = next(iter(e.control.selected), BY_FUND)
            ctx.render()

        controls.append(
            ft.SegmentedButton(
                selected=[view],
                segments=[
                    ft.Segment(value=BY_FUND, label="By fund"),
                    ft.Segment(value=BY_ACCOUNT, label="By account"),
                ],
                on_change=switch,
                show_selected_icon=False,
            )
        )
        if view == BY_ACCOUNT:
            controls.extend(_accounts_table(accounts, portfolios, balances, exports, modes))
        else:
            itemised = {
                p.account_id
                for p in portfolios
                if any(x.quantity and x.instrument_id != CASH_ID for x in p.positions)
            }
            typed = [
                (a.name, balances.get(a.id, (0,))[0])
                for a in accounts
                if a.active
                and a.account_type in INVESTED_TYPES
                and a.id not in itemised
                and balances.get(a.id, (0,))[0]
            ]
            lines = fund_lines(
                [p for p in positions if p.account_id in itemised], names, year_start
            )
            controls.extend(fund_table(ctx, lines, sorted(typed, key=lambda t: -t[1]), year))
        if not portfolios:
            controls.append(note("No positions yet."))
        return controls
    portfolio = next(p for p in ordered if p.account_id == chosen)
    mode = money_in_mode(portfolio, modes)
    controls.extend(_portfolio(ctx, portfolio, names.get(chosen, "?"), accounts, mode))
    return controls


def _portfolio(
    ctx: AppContext, portfolio: AccountPortfolio, name: str, accounts: list, mode: str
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
    by_rule = mode == BY_RULE
    controls: list[ft.Control] = [
        ft.Container(height=4),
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
    if by_rule:
        ready = rule_adds_up(portfolio)
        actions += [
            ft.FilledButton(
                content="Invest by the rule",
                icon=ft.Icons.ADD_CARD,
                on_click=lambda _: invest_dialog(ctx, portfolio, name),
                disabled=not ready,
                tooltip=None if ready else "The rule must add up to 100 %: edit it first",
            ),
            ft.OutlinedButton(
                content="Edit rule",
                icon=ft.Icons.PIE_CHART_OUTLINE,
                on_click=lambda _: rule_dialog(ctx, portfolio, name),
            ),
        ]
    if not portfolio.reconciled:
        actions.append(balance_button(ctx, portfolio.account_id, portfolio.value_minor, name))
    controls.append(
        ft.Row(actions, spacing=12, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)
    )
    if portfolio.missing_prices:
        controls.append(note(f"No price yet for {', '.join(portfolio.missing_prices)}."))

    controls.append(ft.Text("Positions", weight=ft.FontWeight.W_600))
    controls.append(
        ft.Row(
            [
                ft.Text("Ticker", width=110, weight=ft.FontWeight.W_600),
                ft.Text("Name", width=250, weight=ft.FontWeight.W_600),
                money_cell("Units", 80, bold=True),
                money_cell("Price (quoted)", 120, bold=True),
                money_cell("Price (CHF)", 100, bold=True),
                money_cell("Value (CHF)", 120, bold=True),
                money_cell("Gain (CHF)", 120, bold=True),
                money_cell("Now", 70, bold=True),
                money_cell("Rule" if by_rule else "Target", 70, bold=True),
            ]
        )
    )
    total = portfolio.value_minor
    for position in portfolio.positions:
        controls.append(_position(ctx, position, accounts, total, by_rule))

    controls.append(ft.Text("Allocation", weight=ft.FontWeight.W_600))
    controls.append(
        ft.Row(
            [
                ft.Text("Asset class", width=180, weight=ft.FontWeight.W_600),
                money_cell("Value", 130, bold=True),
                money_cell("Weight", 80, bold=True),
                money_cell("Rule" if by_rule else "Target", 80, bold=True),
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
                        else f"{line.gap * 100:+.0f} pts vs " + ("rule" if by_rule else "target"),
                        size=11,
                        color=TEXT_SECONDARY,
                    ),
                ],
                spacing=8,
            )
        )
    controls.extend(portfolio_charts(ctx, portfolio))
    return controls


def quoted_price(p: PositionRow) -> str:
    """The price as quoted, with its currency (CHF when only the CHF price is known)."""
    if p.quote_price is not None and p.quote_currency:
        return f"{p.quote_price:,.2f} {p.quote_currency}".replace(",", "'")
    return "-" if p.price is None else f"{p.price:,.2f} CHF".replace(",", "'")


def _position(
    ctx: AppContext, p: PositionRow, accounts: list, total: int, by_rule: bool = False
) -> ft.Control:
    buy: list[ft.Control] = (
        [] if by_rule else [ft.TextButton(content="Buy", on_click=lambda _: buy_dialog(ctx, p))]
    )
    return ft.Row(
        [
            ft.Text(p.instrument_id, width=110, size=13),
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
            money_cell(_pct(Decimal(p.value_minor) / total, 1) if total else "", 70),
            money_cell(_pct(p.target_weight, 0) if p.target_weight else "", 70, muted=True),
            *buy,
            ft.TextButton(
                content="Sell", on_click=lambda _: sell_dialog(ctx, p), disabled=not p.quantity
            ),
            ft.IconButton(
                icon=ft.Icons.PIE_CHART_OUTLINE,
                tooltip="What the fund holds (for the Overview)",
                on_click=lambda _: mix_dialog(ctx, p),
                visible=p.instrument_id != CASH_ID,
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
        "Cost basis (CHF)", amount_text(position.cost_basis_minor) if position else "0"
    )
    target = text_field(
        "Target weight (%)",
        f"{position.target_weight * 100:.1f}" if position and position.target_weight else "",
        helper="Share of this account's portfolio; empty for none",
    )
    held_in = 0
    if position is not None:
        held_in = len(
            ctx.read(
                lambda r: [
                    p
                    for p in r.list_positions()
                    if p.instrument_id == position.instrument_id and p.quantity
                ]
            )
        )
    ongoing = text_field(
        "Ongoing costs (%)",
        f"{position.expense_ratio * 100:.4f}".rstrip("0").rstrip(".")
        if position and position.expense_ratio is not None
        else "",
        helper="A year, from the fund's factsheet (TER); empty if not known"
        + (f". Applies to the {held_in} accounts holding it" if held_in > 1 else ""),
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
        ratio_text = (ongoing.value or "").replace("%", "").replace(",", ".").strip()
        ratio = parse_decimal(ratio_text, "ongoing costs") / 100 if ratio_text else None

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
            r.set_expense_ratio(symbol, ratio)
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
                ongoing,
                note("The price comes from Yahoo: fetch prices after adding a position."),
            ],
            save,
            extra,
        )
    )


def fetch_prices_dialog(
    ctx: AppContext, fetch: Fetch = yahoo_quote, fetch_history: FetchHistory = yahoo_history
) -> None:
    """Fetch the latest prices, preview them in CHF, save on confirmation. A held fund
    without a price at the end of last year also gets its month-end history (the base of
    the year-to-date change)."""
    year = date.today().year
    instruments, held, based = ctx.read(
        lambda r: (
            r.price_instruments(),
            {p.instrument_id for p in r.list_positions() if p.quantity},
            set(r.year_start_prices(year)),
        )
    )
    if not instruments:
        ctx.notify("No instrument to price: add positions first.", error=True)
        return
    ctx.notify(f"Fetching {len(instruments)} prices from Yahoo Finance...")
    fetched = stage_prices(instruments, fetch)
    unbased = [i for i in instruments if i.id in held and i.id not in based]
    history = stage_history(unbased, fetch_history) if unbased else HistoryFetch()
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

    def commit(r) -> tuple[int, int]:
        return r.commit_prices(fetched.updates), r.commit_price_history(history.prices)

    def save() -> bool:
        return (
            ctx.change(
                commit,
                lambda n: (
                    f"{n[0]} price(s) saved"
                    + (f", and {n[1]} month-end prices for the year-to-date change" if n[1] else "")
                    + ". Set the balances on the Balance sheet (Monthly update) or below."
                ),
            )
            is not None
        )

    based_now = {p.instrument_id for p in history.prices if p.day.year < year}
    history_note = (
        f"Also month-end prices for {len(based_now)} fund(s) without a {year - 1} price "
        "(the base of the year-to-date change)."
        + (
            " Not found: " + ", ".join(i.id for i in unbased if i.id not in based_now) + "."
            if len(based_now) < len(unbased)
            else ""
        )
        if unbased
        else ""
    )

    form = ctx.form(
        "Prices from Yahoo Finance",
        [
            ft.Text(format_price_fetch(fetched), font_family="Consolas", size=11, selectable=True),
            *([note(history_note)] if history_note else []),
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
