"""Real estate screen: a holding's distributions against its loan's interest and insurance,
in CHF, and what the exchange rate changed (engine/carry.py, docs/real_estate_carry.md)."""

from datetime import date
from decimal import Decimal

import flet as ft

from ..data.market_prices import FetchMonthly, yahoo_monthly
from ..services.real_estate import Carry, RealEstateView, carry, fx_series, fx_symbol
from .charts import GRID
from .overview import tile
from .shell import AppContext, money_cell, note, subheading


def _chf(amount: Decimal, signed: bool = False) -> str:
    sign = "-" if amount < 0 else ("+" if signed and amount > 0 else "")
    return f"{sign}CHF {abs(amount):,.0f}".replace(",", "'")


def _plain(amount: Decimal, signed: bool = False) -> str:
    sign = "-" if amount < 0 else ("+" if signed and amount > 0 else "")
    return f"{sign}{abs(amount):,.0f}".replace(",", "'")


def _change(amount: Decimal, down: str, up: str) -> str:
    """'CHF 20'228 smaller' for -20'228."""
    return f"{_chf(abs(amount))} {down if amount < 0 else up}"


def fetch_fx_history(ctx: AppContext, currency: str, fetch: FetchMonthly = yahoo_monthly) -> None:
    """Fetch the monthly history of the currency in CHF from Yahoo and replace the stored one."""
    symbol = fx_symbol(currency)
    rows = fetch(symbol, "Close")
    if not rows:
        ctx.notify(
            f"No history from Yahoo for {symbol}: check the internet connection.", error=True
        )
        return
    ctx.change(
        lambda r: r.replace_market_history(fx_series(currency), rows, "yahoo", date.today()),
        lambda n: f"{currency}/CHF history saved: {n} months.",
    )


def carry_section(ctx: AppContext, view: RealEstateView) -> list[ft.Control]:
    h = view.operation.holding
    if view.operation.loan is None:
        return []
    found = ctx.read(lambda r: carry(r, view))
    button = ft.OutlinedButton(
        content=f"Update the {h.currency}/CHF history (Yahoo)",
        icon=ft.Icons.CLOUD_DOWNLOAD,
        on_click=lambda _: fetch_fx_history(ctx, h.currency),
    )
    controls: list[ft.Control] = [
        ft.Divider(color=GRID),
        subheading(f"{h.name}: distributions against the cost of the loan, in CHF"),
    ]
    if isinstance(found, str):
        if h.currency == "CHF":
            return []
        return [*controls, ft.Row([button, note(found)], wrap=True)]
    return controls + _carry(found, button)


def _carry(c: Carry, button: ft.Control) -> list[ft.Control]:
    if not c.years:
        return [button, note("No loan month or distribution yet.")]
    full = [y for y in c.years if y.months == 12]
    shown = full[-1] if full else c.years[-1]
    since = sum((y.rate_effect_chf for y in c.years), Decimal(0))
    rise = shown.added * c.rate * Decimal("0.1")
    coverage = f"{shown.coverage:.2f}" if shown.coverage is not None else "-"
    effect = shown.rate_effect_chf
    tiles = ft.Row(
        [
            tile(
                f"Net, {shown.year}",
                _chf(shown.net_chf, signed=True),
                f"distributions covered interest and insurance {coverage} times",
            ),
            tile(
                f"You add, {shown.year}",
                _chf(shown.added_chf),
                "interest + insurance + principal - distributions",
            ),
            tile(
                f"Exchange rate effect, {shown.year}",
                _chf(effect, signed=True),
                f"{'lighter' if effect <= 0 else 'heavier'} than at {c.reference:.4f} "
                f"(purchase); since purchase {_chf(since, signed=True)}",
            ),
            tile(
                f"If the {c.currency} rises 10 %",
                f"{_chf(rise, signed=True)} a year",
                f"you pay more {c.currency} than you receive"
                if rise > 0
                else f"you receive more {c.currency} than you pay",
            ),
        ],
        spacing=12,
        wrap=True,
    )
    header = ft.Row(
        [
            ft.Text("Year", width=70, weight=ft.FontWeight.W_600),
            money_cell(f"{c.currency}/CHF", 70, bold=True),
            money_cell("Distributions", 100, bold=True),
            money_cell("Interest + insurance", 145, bold=True),
            money_cell("Net", 75, bold=True),
            money_cell("Coverage", 75, bold=True),
            money_cell("Principal", 80, bold=True),
            money_cell("You add", 80, bold=True),
            money_cell("Rate effect", 90, bold=True),
        ],
        spacing=4,
    )
    rows: list[ft.Control] = [header]
    today = date.today()
    for y in c.years:
        label = str(y.year)
        if y.months < 12:
            label += " (to date)" if y.year == today.year else f" ({y.months} m)"
        rows.append(
            ft.Row(
                [
                    ft.Text(label, width=70, size=13),
                    money_cell(f"{y.rate:.4f}", 70),
                    money_cell(
                        _plain(y.distributions_chf)
                        + (f" ({y.payments})" if y.payments not in (0, 4) else ""),
                        100,
                    ),
                    money_cell(_plain(y.cost_chf), 145),
                    money_cell(_plain(y.net_chf, signed=True), 75),
                    money_cell(f"{y.coverage:.2f}" if y.coverage is not None else "-", 75),
                    money_cell(_plain(y.principal_chf), 80),
                    money_cell(_plain(y.added_chf), 80),
                    money_cell(_plain(y.rate_effect_chf, signed=True), 90),
                ],
                spacing=4,
            )
        )
    b = c.balance
    return [
        ft.Row([button, note(f"Rates {c.history[0]} to {c.history[1]}.")], wrap=True),
        tiles,
        *rows,
        note(
            "CHF, by year of payment, before tax. Distributions at the rate of their payment "
            f"day; interest, insurance and principal at the month's {c.currency}/CHF. The "
            "principal is not a cost (it builds equity) but is money added all the same. Rate "
            "effect: what you add at the actual rates minus at the rate at purchase "
            f"({c.reference:.4f}, {c.reference_month}); negative means lighter. A quarter is "
            "paid the month after it ends."
        ),
        note(
            f"On the balance sheet, at today's {c.rate:.4f} against {c.reference:.4f}: the loan "
            f"is {_change(b.loan, 'smaller', 'larger')} and the holding's value "
            f"{_change(b.value, 'smaller', 'larger')} in CHF, so your equity in the operation "
            f"is {_change(b.equity, 'worse', 'better')}."
        ),
    ]
