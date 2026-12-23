"""Investments screen charts: the account's value over time, and today's units at past prices.

1. The quarterly relative change of the account's balance-sheet balance (as on the Overview),
   deposits and withdrawals included; then, from the day trades are recorded in the app, each
   quarter split into money in or out (buys and sales) and value change.
2. A backtest: the units held today valued at each month's last close (Yahoo history, in CHF
   at that month's exchange rate). It shows how today's mix would have moved, without the
   effect of buying over time. Projections will start from it.
"""

from datetime import date
from decimal import Decimal

import flet as ft

from ..data.market_prices import FetchHistory, stage_history, yahoo_history
from ..engine.portfolio import (
    AccountPortfolio,
    Backtest,
    Trade,
    TradeDay,
    backtest,
    split_period,
    trades_by_day,
)
from ..models.money import chart_value
from .charts import CATEGORICAL, line_chart, section
from .overview import TEXT_SECONDARY, quarter_chart, quarter_summary
from .overview_model import ChartPoint, QuarterChange, format_chf, quarterly_changes
from .shell import AppContext, money_cell, note

BACKTEST_COLOR = CATEGORICAL[2]  # aqua: the investment category's colour


def time_labels(days: list[date]) -> dict[float, str]:
    """Axis labels: each year's first point; quarters when the span is under two years."""
    labels: dict[float, str] = {}
    if not days:
        return labels
    span_years = (days[-1] - days[0]).days / 365
    seen: set[str] = set()
    for day in days:
        if span_years >= 2:
            key = text = str(day.year)
        else:
            key = f"{day.year}-{(day.month - 1) // 3}"
            text = day.strftime("%b %y")
        if key not in seen:
            seen.add(key)
            labels[float(day.toordinal())] = text
    return labels


def growth_text(first: tuple[date, int], last: tuple[date, int]) -> str:
    """From CHF a (date) to CHF b: +x % (+y %/yr)."""
    (start, low), (end, high) = first, last
    text = f"From {format_chf(low)} ({start:%b %Y}) to {format_chf(high)} ({end:%b %Y})"
    if low <= 0:
        return text + "."
    total = Decimal(high) / Decimal(low) - 1
    years = (end - start).days / 365.25
    if years < 1:
        return text + f": {total:+.1%}."
    yearly = (Decimal(high) / Decimal(low)) ** Decimal(1 / years) - 1
    return text + f": {total:+.1%}, {yearly:+.1%} a year."


def _points(values: list[tuple[date, int]]) -> list[tuple[float, float, str]]:
    return [
        (float(day.toordinal()), chart_value(minor), f"{day:%d %b %Y}: {format_chf(minor)}")
        for day, minor in values
    ]


def _chart(values: list[tuple[date, int]], name: str, color: str) -> ft.Control:
    chart = line_chart(
        [(name, _points(values), color, False)], time_labels([d for d, _ in values]), 240
    )
    return ft.Container(chart, padding=ft.Padding.only(right=16, top=8), width=900)


def _quarters(history: list[tuple[date, int]]) -> list[QuarterChange]:
    if not history:
        return []
    points = [
        ChartPoint((day - history[0][0]).days, chart_value(minor), day, minor)
        for day, minor in history
    ]
    return [q for q in quarterly_changes(points) if q.relative is not None]


def quarterly_section(quarters: list[QuarterChange]) -> list[ft.Control]:
    controls = section(
        "Quarterly change in value",
        "Change of the account's balance from the last snapshot of the previous quarter to "
        "the last of the quarter, relative to the balance at the start; money put in or "
        "taken out included. A lighter bar is the quarter in progress; hover for amounts.",
    )
    if not quarters:
        return controls + [note("Snapshots in two quarters are needed for a chart.")]
    controls.append(
        ft.Container(quarter_chart(quarters), padding=ft.Padding.only(right=16, top=8), width=900)
    )
    controls.append(note(quarter_summary(quarters)))
    return controls


SPLIT_WIDTHS = (110, 120, 110, 110, 120, 80, 120)


def _split_row(cells: list[str], bold: bool = False) -> ft.Control:
    label, *amounts = cells
    return ft.Row(
        [
            ft.Text(
                label, width=SPLIT_WIDTHS[0], size=13, weight=ft.FontWeight.W_600 if bold else None
            )
        ]
        + [
            money_cell(text, width, bold=bold)
            for text, width in zip(amounts, SPLIT_WIDTHS[1:], strict=True)
        ],
        spacing=8,
    )


def split_section(
    history: list[tuple[date, int]],
    quarters: list[QuarterChange],
    trades: list[Trade],
    tracked_from: date | None,
) -> list[ft.Control]:
    """Each quarter since trades are recorded: money in or out, and value change."""
    controls = section(
        "Money in and out versus value change",
        "Value change = change in balance - money put in + money taken out. Return = value "
        "change over the starting balance plus each flow weighted by the time it was invested "
        "(Modified Dietz).",
    )
    if tracked_from is None:
        return controls
    rows = [q for q in quarters if q.start >= tracked_from]
    since = [(d, m) for d, m in history if d >= tracked_from]
    if not rows and len(since) < 2:
        return controls + [
            note(
                f"Buys and sales are recorded in the app from {tracked_from}. Each quarter "
                "that starts after that date will be split here; until then, the quarterly "
                "change above mixes money in or out with value change."
            )
        ]
    controls.append(
        _split_row(
            ["Quarter", "Start", "Bought", "Sold", "Value change", "Return", "End"], bold=True
        )
    )
    periods = [
        (
            q.label + ("" if q.complete else " (in progress)"),
            q.start,
            q.end,
            q.start_minor,
            q.end_minor,
        )
        for q in rows
    ]
    if len(since) >= 2:
        periods.append(
            (f"Since {since[0][0]}", since[0][0], since[-1][0], since[0][1], since[-1][1])
        )
    for label, start, end, start_minor, end_minor in periods:
        split = split_period(start, end, start_minor, end_minor, trades)
        ret = split.value_return
        controls.append(
            _split_row(
                [
                    label,
                    format_chf(split.start_minor),
                    format_chf(split.bought_minor),
                    format_chf(split.sold_minor),
                    format_chf(split.value_change_minor, signed=True),
                    "-" if ret is None else f"{ret:+.1%}",
                    format_chf(split.end_minor),
                ],
                bold=label.startswith("Since"),
            )
        )
    controls.append(
        note(
            "Uses the balance-sheet balances: set the balance after each buy or sale, or at "
            "least at each monthly update, for the split to be exact."
        )
    )
    return controls


DAYS_SHOWN = 20  # trade days listed, the latest first


def trades_section(ctx: AppContext, trades: list[Trade]) -> list[ft.Control]:
    controls = section(
        "Trades",
        "Buys and sales recorded in the app (Buy and Sell in the positions table, or the "
        "yearly transaction list), netted per day; click a day for its trades.",
    )
    if not trades:
        return controls + [note("None yet.")]
    days = trades_by_day(trades)
    for day in reversed(days[-DAYS_SHOWN:]):
        controls += _trade_day(ctx, day)
    if len(days) > DAYS_SHOWN:
        controls.append(note(f"The latest {DAYS_SHOWN} of {len(days)} trade days."))
    return controls


def _trade_day(ctx: AppContext, day: TradeDay) -> list[ft.Control]:
    chevron = ft.Icon(ft.Icons.CHEVRON_RIGHT, size=16, color=TEXT_SECONDARY)
    inside = ft.Column([_trade_row(ctx, t) for t in day.trades], spacing=0, visible=False)

    def toggle(_) -> None:
        inside.visible = not inside.visible
        chevron.icon = ft.Icons.EXPAND_MORE if inside.visible else ft.Icons.CHEVRON_RIGHT
        ctx.page.update()

    count = len(day.trades)
    head = ft.Container(
        ft.Row(
            [
                chevron,
                ft.Text(str(day.day), width=84, size=13),
                ft.Text(f"{count} trade{'s' if count > 1 else ''}", width=70, size=13),
                money_cell(f"in {format_chf(day.bought_minor)}" if day.bought_minor else "", 130),
                money_cell(f"out {format_chf(day.sold_minor)}" if day.sold_minor else "", 130),
                money_cell(format_chf(day.net_minor, signed=True), 120),
                ft.Text(
                    "net money in" if day.net_minor >= 0 else "net money out",
                    size=11,
                    italic=True,
                    color=TEXT_SECONDARY,
                    width=100,
                ),
            ],
            spacing=8,
        ),
        on_click=toggle,
        tooltip="Show or hide this day's trades",
    )
    return [head, inside]


def _trade_row(ctx: AppContext, t: Trade) -> ft.Control:
    kind = "Buy" if t.units > 0 else "Sell"
    return ft.Container(
        ft.Row(
            [
                ft.Text(str(t.trade_date), width=100, size=13),
                ft.Text(kind, width=50, size=13),
                ft.Text(t.instrument_id, width=120, size=13),
                money_cell(f"{abs(t.units).normalize():f} units", 110),
                money_cell(format_chf(abs(t.cash_minor)), 120),
                ft.Text(
                    "money in" if t.cash_minor > 0 else "money out",
                    size=11,
                    italic=True,
                    color=TEXT_SECONDARY,
                    width=80,
                ),
                ft.TextButton(
                    content="Undo",
                    icon=ft.Icons.UNDO,
                    on_click=lambda _, t=t, kind=kind: ctx.confirm(
                        f"Undo this {kind.lower()} of {t.instrument_id}?",
                        "The trade is deleted."
                        if t.imported
                        else "The units and cost basis are restored and the trade is deleted.",
                        lambda: ctx.change(lambda r: r.undo_trade(t.id), "Trade undone."),
                        "Undo",
                    ),
                ),
            ],
            spacing=8,
        ),
        padding=ft.Padding.only(left=24),
    )


def backtest_section(
    ctx: AppContext, portfolio: AccountPortfolio, result: Backtest
) -> list[ft.Control]:
    controls = section(
        "Today's units at past prices",
        "What the positions held today were worth at each month's last close (Yahoo, in CHF "
        "at that month's exchange rate): how this mix moved, before any buying or selling.",
    )
    fetch = ft.TextButton(
        content="Fetch price history (Yahoo, 5 years)",
        icon=ft.Icons.HISTORY,
        on_click=lambda _: fetch_history(ctx, portfolio),
    )
    points = list(result.points)
    if len(points) < 2:
        return controls + [note("No price history yet."), fetch]
    summary = growth_text(points[0], points[-1])
    if result.limited_by:
        summary += f" Starts {points[0][0]:%b %Y}: {result.limited_by} has no earlier price."
    controls.append(note(summary))
    controls.append(_chart(points, "Today's units", BACKTEST_COLOR))
    controls.append(fetch)
    return controls


def portfolio_charts(ctx: AppContext, portfolio: AccountPortfolio) -> list[ft.Control]:
    account_id = portfolio.account_id
    units = {p.instrument_id: p.quantity for p in portfolio.positions}

    def load(r):
        history = [
            (e.snapshot_date, e.amount_minor) for e in r.entry_rows() if e.account_id == account_id
        ]
        result = backtest(units, r.price_history(list(units)))
        return history, result, r.list_trades(account_id), r.trades_tracked_from()

    history, result, trades, tracked_from = ctx.read(load)
    quarters = _quarters(history)
    return (
        quarterly_section(quarters)
        + split_section(history, quarters, trades, tracked_from)
        + trades_section(ctx, trades)
        + backtest_section(ctx, portfolio, result)
    )


def fetch_history(
    ctx: AppContext, portfolio: AccountPortfolio, fetch: FetchHistory = yahoo_history
) -> None:
    """Fetch month-end closes for the account's positions and store them (a price already
    stored on a day is kept). Only ticker symbols are sent to Yahoo."""
    held = {p.instrument_id for p in portfolio.positions if p.quantity}
    instruments = [i for i in ctx.read(lambda r: r.price_instruments()) if i.id in held]
    ctx.notify(f"Fetching {len(instruments)} price histories from Yahoo Finance...")
    fetched = stage_history(instruments, fetch)
    if not fetched.prices:
        ctx.notify("No price history found: check the internet connection.", error=True)
        return
    missing = ", ".join(i.id for i, _ in fetched.missing)
    ctx.change(
        lambda r: r.commit_price_history(fetched.prices),
        lambda added: (
            f"{added} month-end prices added." + (f" Not found: {missing}." if missing else "")
        ),
    )
