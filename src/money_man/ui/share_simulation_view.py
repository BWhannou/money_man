"""Equity plan screen: a model of the UBS share price (engine/share_simulation.py), the
break-even of each cycle not vested yet, the chance of a loss at vesting and its put value."""

from typing import Any

import flet as ft

from ..engine.share_simulation import PERCENTILES, backtest, chance_below, price_at
from ..services.investments import EquitySummary
from ..services.share_simulation import (
    cycle_risks,
    measures,
    risk_free,
    ubs_prices,
    window_months,
)
from .charts import line_chart
from .overview import TEXT_SECONDARY, tile
from .overview_model import format_chf
from .shell import AppContext, dropdown, money_cell, note, subheading

CUSTOM = "custom"
RISK_FREE = "risk_free"
OUTER, INNER, MEDIAN, BREAK_EVEN = "#9fc6f2", "#5a9fe8", "#257de0", "#ec4647"


def _pct(value: float, digits: int = 0) -> str:
    return f"{value * 100:.{digits}f} %"


def simulation_section(ctx: AppContext, summary: EquitySummary) -> list[ft.Control]:
    if summary.price is None or summary.price_date is None:
        return []
    found = ctx.read(lambda r: (measures(r), risk_free(r), ubs_prices(r)))
    windows, rate, prices = found
    if not windows:
        return []
    extra = ctx.state.extra
    window = next((m for m in windows if m.key == extra.get("sim_vol")), windows[0])
    choice = extra.get("sim_mu", RISK_FREE)
    custom = float(extra.get("sim_mu_custom", 6))
    horizon = int(extra.get("sim_years", 3))
    past = {f"past_{m.key}": m for m in windows}
    if choice == RISK_FREE:
        mu = rate
    elif choice in past:
        mu = past[choice].past_return
    else:
        choice, mu = CUSTOM, custom / 100
    sigma = window.volatility
    price = float(summary.price)

    def set_value(key: str, cast: Any = str):
        def handler(e: Any) -> None:
            extra[key] = cast(e.control.value)
            ctx.render()

        return handler

    vol_field = dropdown(
        "Volatility",
        [(m.key, f"{_pct(m.volatility, 1)} ({m.label})") for m in windows],
        window.key,
        260,
    )
    vol_field.on_select = set_value("sim_vol")
    mu_field = dropdown(
        "Expected return",
        [(RISK_FREE, f"{_pct(rate, 1)} (risk-free rate)")]
        + [(f"past_{m.key}", f"{_pct(m.past_return, 1)} (past, {m.label})") for m in windows]
        + [(CUSTOM, "Your own")],
        choice,
        260,
    )
    mu_field.on_select = set_value("sim_mu")
    controls_row: list[ft.Control] = [vol_field, mu_field]
    if choice == CUSTOM:
        own = ft.Slider(min=-5, max=15, divisions=20, value=custom, label="{value} %", width=220)
        own.on_change_end = set_value("sim_mu_custom", float)
        controls_row.append(ft.Column([ft.Text(f"Your own: {custom:.0f} %", size=12), own]))
    years = ft.Slider(min=1, max=10, divisions=9, value=horizon, label="{value} y", width=220)
    years.on_change_end = set_value("sim_years", lambda v: int(round(float(v))))
    controls_row.append(ft.Column([ft.Text(f"Horizon: {horizon} years", size=12), years]))

    end = [price_at(price, mu, sigma, horizon, q) for q in PERCENTILES]
    tiles = ft.Row(
        [
            tile("Share price", f"CHF {price:.2f}", f"on {summary.price_date}"),
            tile(f"Median in {horizon} years", f"CHF {end[2]:.2f}", "half above, half below"),
            tile(
                "Chance below today",
                _pct(chance_below(price, price, mu, sigma, horizon)),
                f"in {horizon} years",
            ),
        ],
        spacing=12,
        wrap=True,
    )

    risks = cycle_risks(summary, mu, sigma, rate)
    months = horizon * 12
    start = summary.price_date
    series = []
    for q, colour in zip(PERCENTILES, (OUTER, INNER, MEDIAN, INNER, OUTER), strict=True):
        series.append(
            (
                f"{q:.0%}",
                [
                    (
                        float(m),
                        price_at(price, mu, sigma, m / 12, q),
                        f"{q:.0%}: CHF {price_at(price, mu, sigma, m / 12, q):.2f}",
                    )
                    for m in range(months + 1)
                ],
                colour,
                False,
            )
        )
    for risk in risks:
        last = min(risk.years * 12, months)
        text = f"Break-even {risk.plan_year}: CHF {risk.break_even:.2f}"
        series.append(
            (
                text,
                [(0.0, risk.break_even, text), (last, risk.break_even, text)],
                BREAK_EVEN,
                True,
            )
        )
    labels = {
        float(12 * y): f"{start.day:02d}.{start.month:02d}.{start.year + y}"
        for y in range(horizon + 1)
    }

    rows: list[ft.Control] = [
        ft.Row(
            [
                ft.Text("Cycle", width=60, weight=ft.FontWeight.W_600),
                money_cell("Vests in", 80, bold=True),
                money_cell("Bought at", 90, bold=True),
                money_cell("Break-even", 100, bold=True),
                money_cell("Shares at vesting", 140, bold=True),
                ft.Container(
                    ft.Text(
                        "Chance of a loss at vesting",
                        weight=ft.FontWeight.W_600,
                        text_align=ft.TextAlign.RIGHT,
                        tooltip="The price below the break-even price on the vesting day",
                    ),
                    width=210,
                    alignment=ft.Alignment.CENTER_RIGHT,
                ),
                money_cell("Put (insurance)", 140, bold=True),
            ],
            spacing=4,
        )
    ]
    for risk in risks:
        rows.append(
            ft.Row(
                [
                    ft.Text(str(risk.plan_year), width=60),
                    money_cell(f"{risk.years:.1f} y", 80),
                    money_cell(f"{risk.average_price:.2f}", 90),
                    money_cell(f"{risk.break_even:.2f}", 100),
                    money_cell(f"{risk.shares:,.1f}".replace(",", "'"), 140),
                    money_cell(_pct(risk.chance_loss), 210),
                    money_cell(format_chf(round(risk.put_total * 100)), 140),
                ],
                spacing=4,
            )
        )
    held = summary.outstanding_shares
    held_row = ft.Row(
        [ft.Text(f"Your {held} purchased shares in {horizon} years", width=280)]
        + [money_cell(format_chf(round(v * held * 100)), 110) for v in end],
        spacing=4,
    )
    held_header = ft.Row(
        [ft.Text("", width=280)]
        + [money_cell(f"{q:.0%}" if q != 0.5 else "Median", 110, bold=True) for q in PERCENTILES],
        spacing=4,
    )
    return [
        subheading("Share price simulation"),
        note(
            "A model, not a forecast: geometric Brownian motion (the model under Black-Scholes), "
            "with the volatility measured on monthly prices (dividends reinvested) and the "
            "expected return you choose. Real crashes are more frequent than the model assumes. "
            "Terms, their Black-Scholes names and formulas: docs/share_simulation.md."
        ),
        ft.Row(controls_row, spacing=16, wrap=True),
        tiles,
        ft.Row(
            [
                ft.Text(
                    "Lines: 5 %, 25 %, median, 75 %, 95 % of the model;",
                    size=12,
                    color=TEXT_SECONDARY,
                ),
                ft.Text(
                    "dashed red: each cycle's break-even, up to its vesting day.",
                    size=12,
                    color=BREAK_EVEN,
                ),
            ],
            wrap=True,
        ),
        line_chart(series, labels, height=300),
        held_header,
        held_row,
        ft.Container(height=8),
        *rows,
        *_backtest_rows(prices, horizon, window.key, choice, mu),
        note(
            "Break-even: cost / (shares bought + matches x (1 - "
            f"{_pct(float(summary.withholding))} withheld)). The chance of a loss uses the "
            "expected return; the put is priced with the risk-free rate "
            f"({_pct(rate, 1)}): what insuring the cycle would cost. Both assume you are "
            "still employed on the vesting day (else the matches are lost) and leave out the "
            "dividends of the shares bought."
        ),
    ]


def _backtest_rows(
    prices: list[float], horizon: int, window: str, choice: str, mu: float
) -> list[ft.Control]:
    """The model replayed on the past with today's choices: how often the real price ended
    in each band, against what the model announced."""
    past = choice.removeprefix("past_") if choice.startswith("past_") else None
    result = backtest(
        prices,
        horizon * 12,
        window_months(window),
        None if past else mu,
        window_months(past) if past else None,
    )
    if result is None:
        return [note("Not enough price history to test the model on the past.")]

    def row(label: str, model: str, seen: float, bold: bool = False) -> ft.Control:
        return ft.Row(
            [
                ft.Text(label, width=300, weight=ft.FontWeight.W_600 if bold else None),
                money_cell(model, 110, bold=bold),
                money_cell(_pct(seen) if not bold else "Happened", 110, bold=bold),
            ],
            spacing=4,
        )

    return [
        ft.Container(height=8),
        subheading(f"Reliability: the model replayed on the past, {horizon}-year horizon"),
        note(
            f"From each month since {5 if window != '10y' else 10} years after the history "
            "starts, the bands the model gave with the data known then, against the price "
            f"{horizon} years later. {result.tests} starting months, but they overlap: only "
            f"about {result.independent} independent {horizon}-year periods, so the figures "
            "are rough."
        ),
        row("", "Model says", 0, bold=True),
        row("Below the 5 % line", "5 %", result.below_5),
        row("Between 25 % and 75 %", "50 %", result.inside_25_75),
        row("Between 5 % and 95 %", "90 %", result.inside_5_95),
        row("Above the 95 % line", "5 %", result.above_95),
        row(
            "Ended below the starting price",
            _pct(result.chance_below_start),
            result.ended_below_start,
        ),
    ]
