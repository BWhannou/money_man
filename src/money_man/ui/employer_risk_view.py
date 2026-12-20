"""The "UBS risk" section of the Equity plan screen (docs/employer_risk.md)."""

import json
from datetime import date
from decimal import Decimal

import flet as ft

from ..data.market_prices import RISK_SERIES, FetchMonthly, MonthlyRows, yahoo_monthly
from ..models.month import Month
from ..services.employer_risk import BUY_COST_KEY, JOB_LOSS_KEY, EmployerRisk, employer_risk
from .investments_page import parse_decimal
from .overview import TEXT_SECONDARY
from .overview_model import format_chf
from .shell import AppContext, note, text_field
from .table_style import badge, header_row, line_row, text_cell, title_row
from .theme import FALL

WARN = FALL
LABEL_W, CELL_W = 300, 130
WIDTH = LABEL_W + 4 * CELL_W + 4 * 8 + 16


def _pct(value: float, digits: int = 0, signed: bool = False) -> str:
    text = f"{value * 100:+.{digits}f} %" if signed else f"{value * 100:.{digits}f} %"
    return text.replace("-", "−")


def _within(months: int) -> str:
    years = months // 12
    return f"Within {years} year" + ("s" if years > 1 else "")


def _chf(minor: int, signed: bool = False) -> str:
    return format_chf(minor, signed=signed).replace("-", "−")


def _cell(text: str, width: int = CELL_W, *, bold: bool = False, red: bool = False) -> ft.Control:
    return ft.Container(
        ft.Text(
            text,
            size=13,
            weight=ft.FontWeight.W_600 if bold else None,
            color=WARN if red else None,
            text_align=ft.TextAlign.RIGHT,
        ),
        width=width,
        alignment=ft.Alignment.CENTER_RIGHT,
    )


def _label(text: str, detail: str = "", width: int = LABEL_W) -> ft.Control:
    lines: list[ft.Control] = [ft.Text(text, size=13)]
    if detail:
        lines.append(ft.Text(detail, size=11, color=TEXT_SECONDARY))
    return ft.Container(ft.Column(lines, spacing=0), width=width)


def _sub(title: str, text: str) -> list[ft.Control]:
    return [
        ft.Container(
            ft.Text(title, size=14, weight=ft.FontWeight.W_600), margin=ft.Margin.only(top=18)
        ),
        ft.Container(note(text), width=WIDTH),
    ]


def employer_risk_section(ctx: AppContext, fetch: FetchMonthly = yahoo_monthly) -> list[ft.Control]:
    risk = ctx.read(employer_risk)
    if risk is None:
        return []
    menu = ft.PopupMenuButton(
        icon=ft.Icons.MORE_VERT,
        tooltip="More actions",
        items=[
            ft.PopupMenuItem(
                content="Update the price history (Yahoo)",
                icon=ft.Icons.CLOUD_DOWNLOAD,
                on_click=lambda _: fetch_history(ctx, fetch),
            ),
            ft.PopupMenuItem(
                content="Assumptions",
                icon=ft.Icons.TUNE,
                on_click=lambda _: assumptions_dialog(ctx, risk),
            ),
        ],
    )
    when = f"price CHF {risk.price:.2f}" + (f" on {risk.price_date}" if risk.price_date else "")
    if risk.history:
        when += f" · history {risk.history[0]} to {risk.history[1]}, fetched {risk.fetched_on}"
    controls: list[ft.Control] = [
        title_row("UBS risk", [menu], WIDTH),
        ft.Text(when, size=12, color=TEXT_SECONDARY),
    ]
    controls += _exposure(risk)
    controls += _stress(risk)
    if not risk.history:
        controls.append(
            ft.Container(
                note(
                    "No price history yet: ⋮ Update the price history fetches UBSG, the MSCI "
                    "World index, USD/CHF and an MSCI World ETF from Yahoo (only the symbols "
                    "are sent), for the chance of a loss and the switch to the market."
                ),
                width=WIDTH,
                margin=ft.Margin.only(top=12),
            )
        )
        return controls
    controls += _odds(risk)
    controls += _switch(risk)
    return controls


def _exposure(risk: EmployerRisk) -> list[ft.Control]:
    def share(minor: int) -> str:
        return _pct(minor / risk.net_worth_minor, 1) if risk.net_worth_minor > 0 else "–"

    rows = [
        (
            "Owned shares",
            f"{risk.owned_shares} at the latest price; locked 3 years from purchase",
            risk.owned_minor,
            share(risk.owned_minor),
            False,
        ),
        (
            "Unvested matches",
            "after withholding; lost if you leave",
            risk.unvested_net_minor,
            share(risk.unvested_net_minor),
            True,
        ),
        (
            "Purchases, next 12 months",
            f"{_chf(risk.purchases_minor // 12)} a month, from the payslips",
            risk.purchases_minor,
            share(risk.purchases_minor),
            False,
        ),
        ("Bonus", "net, as last year", risk.bonus_minor, share(risk.bonus_minor), False),
        (
            "Salary",
            f"gross, {_chf(risk.gross_monthly_minor)} a month",
            risk.gross_monthly_minor * 12,
            "–",
            False,
        ),
    ]
    controls = _sub(
        "What depends on UBS",
        "Only the owned shares count in net worth; the rest depends on UBS too.",
    )
    controls.append(
        header_row(
            [
                text_cell("", LABEL_W),
                text_cell("CHF", CELL_W, muted=True, right=True, size=12),
                text_cell("Of net worth", CELL_W, muted=True, right=True, size=12),
            ],
            LABEL_W + 2 * CELL_W + 32,
        )
    )
    for label, detail, minor, of_worth, contingent in rows:
        name: list[ft.Control] = [ft.Text(label, size=13)]
        if contingent:
            name.append(badge("contingent", "Not in net worth: it depends on staying employed"))
        controls.append(
            line_row(
                [
                    ft.Container(
                        ft.Column(
                            [
                                ft.Row(name, spacing=6),
                                ft.Text(detail, size=11, color=TEXT_SECONDARY),
                            ],
                            spacing=0,
                        ),
                        width=LABEL_W,
                    ),
                    _cell(_chf(minor)),
                    _cell(of_worth),
                ],
                LABEL_W + 2 * CELL_W + 32,
            )
        )
    return controls


def _case_detail(risk: EmployerRisk, name: str, fall: float, bonus: bool, job: bool) -> str:
    parts = [_pct(-fall)]
    if job:
        parts.append("job lost")
    elif bonus:
        parts.append("no bonus")
    frequency = risk.case_frequency.get(name)
    if frequency is not None and risk.history:
        since = Month.parse(risk.history[0]).year
        parts.append(
            f"{_pct(frequency, 1 if frequency < 0.05 else 0)} of 12-month windows since {since}"
            if frequency
            else f"never in 12 months since {since}"
        )
    return " · ".join(parts)


def _stress(risk: EmployerRisk) -> list[ft.Control]:
    controls = _sub(
        "Stress cases",
        "Each case: the price falls, and what tends to come with it. Matches fall with the "
        "price, or are lost with the job. Totals as a share of net worth "
        f"({_chf(risk.net_worth_minor)}).",
    )
    controls.append(
        header_row(
            [
                text_cell("Case", LABEL_W, muted=True, size=12),
                text_cell("Shares", CELL_W, muted=True, right=True, size=12),
                text_cell("Matches, bonus", CELL_W, muted=True, right=True, size=12),
                text_cell("Pay, before tax", CELL_W, muted=True, right=True, size=12),
                text_cell("Total", CELL_W, muted=True, right=True, size=12),
            ],
            WIDTH,
        )
    )
    for case in risk.cases:
        total = case.total_minor
        share = f" ({_pct(total / risk.net_worth_minor, 1)})" if risk.net_worth_minor > 0 else ""
        controls.append(
            line_row(
                [
                    _label(
                        case.name,
                        _case_detail(risk, case.name, case.fall, case.bonus_lost, case.job_lost),
                    ),
                    _cell(_chf(case.shares_minor), red=True),
                    _cell(_chf(case.contingent_minor), red=case.contingent_minor < 0),
                    _cell(_chf(case.income_minor) if case.income_minor else "–", red=True),
                    _cell(_chf(total) + share, bold=True, red=True),
                ],
                WIDTH,
            )
        )
    job = risk.job
    text = (
        f"Job lost: unemployment pay of {_pct(job.rate)} of the insured salary (at most "
        f"{_chf(job.insured_cap_minor)} a month) for {job.months} months, "
        f"{_chf(risk.unemployment_pay_minor)} a month before tax against "
        f"{_chf(risk.gross_monthly_minor)} of gross pay."
    )
    if risk.outflows_minor:
        text += (
            f" The Cash projection's outflows are {_chf(risk.outflows_minor)} a month."
            if risk.unemployment_pay_minor >= risk.outflows_minor
            else f" It would not cover the Cash projection's outflows of "
            f"{_chf(risk.outflows_minor)} a month."
        )
    text += " Change it in ⋮ Assumptions."
    controls.append(ft.Container(note(text), width=WIDTH, margin=ft.Margin.only(top=6)))
    return controls


def _odds(risk: EmployerRisk) -> list[ft.Control]:
    if not risk.odds or not risk.history:
        return []
    width = LABEL_W + 2 * 180 + 32
    controls = _sub(
        "How likely a loss is",
        f"10'000 paths drawn from UBS's own monthly returns since {risk.history[0][:4]} "
        "(dividends reinvested), 6 months at a time so a crisis keeps its run of bad months. "
        "3 years: how long a purchase stays locked.",
    )
    controls.append(
        header_row(
            [
                text_cell("Chance of", LABEL_W, muted=True, size=12),
                *[text_cell(_within(o.months), 180, muted=True, right=True) for o in risk.odds],
            ],
            width,
        )
    )
    rows = [
        ("losing more than 20 %", [_pct(o.below_20) for o in risk.odds], False),
        ("losing more than half", [_pct(o.below_50) for o in risk.odds], False),
        (
            "the worst 1 in 20, on the owned shares",
            [
                f"{_pct(o.worst_1_in_20, signed=True)} · "
                f"{_chf(round(risk.owned_minor * o.worst_1_in_20), signed=True)}"
                for o in risk.odds
            ],
            True,
        ),
        ("median, for scale", [_pct(o.median, signed=True) for o in risk.odds], False),
    ]
    for label, cells, red in rows:
        controls.append(line_row([_label(label), *[_cell(c, 180, red=red) for c in cells]], width))
    return controls


def _switch(risk: EmployerRisk) -> list[ft.Control]:
    s, release = risk.switch, risk.release
    if s is None:
        return []
    amount = release.value_minor if release else risk.owned_minor
    on = (
        f"the {release.day} release ({release.shares} shares and their matches, {_chf(amount)})"
        if release
        else f"the owned shares ({_chf(amount)})"
    )
    dividend = f"{risk.dividend * 100:.2f} %" if risk.dividend is not None else "–"
    controls = _sub(
        "Switching to MSCI World, 12 months later",
        f"If UBS shares had been sold and the money put in MSCI World, how much more or less "
        f"after 12 months: every 12-month window from {s.first} to {s.last} ({s.windows}, "
        f"overlapping). MSCI World in CHF with {dividend} a year of dividends, measured on an "
        f"MSCI World ETF. Amounts on {on}. History, not a forecast: it shows how far apart "
        "the two can end up, not which will do better next year.",
    )
    controls.append(
        header_row(
            [
                text_cell("A switch after 12 months", LABEL_W, muted=True, size=12),
                text_cell("Windows", CELL_W, muted=True, right=True, size=12),
                text_cell("Gap", CELL_W, muted=True, right=True, size=12),
                text_cell("CHF", CELL_W, muted=True, right=True, size=12),
            ],
            LABEL_W + 3 * CELL_W + 40,
        )
    )
    rows = [
        (
            "left you better off",
            _pct(s.better),
            "median " + _pct(s.median_better, 1, True),
            s.median_better,
        ),
        (
            "left you worse off",
            _pct(1 - s.better),
            "median " + _pct(s.median_worse, 1, True),
            s.median_worse,
        ),
        ("worst 1 in 10 (UBS ran ahead)", "", _pct(s.worst_1_in_10, 1, True), s.worst_1_in_10),
        ("best 1 in 10 (UBS fell behind)", "", _pct(s.best_1_in_10, 1, True), s.best_1_in_10),
        ("median gap, all windows", "", _pct(s.median_gap, 1, True), s.median_gap),
    ]
    for label, windows, gap, value in rows:
        controls.append(
            line_row(
                [
                    _label(label),
                    _cell(windows),
                    _cell(gap),
                    _cell(_chf(round(amount * value), signed=True), red=value < 0),
                ],
                LABEL_W + 3 * CELL_W + 40,
            )
        )
    costs = [
        (
            "cost: the sale",
            f"{risk.sale_cost * 100:.2f} % of your recorded sales"
            if risk.sale_cost is not None
            else "no sale recorded",
            risk.sale_cost,
        ),
        (
            "cost: buying the ETF",
            f"{risk.buy_cost * 100:.2f} %, your assumption"
            if risk.buy_cost is not None
            else "not set: ⋮ Assumptions",
            risk.buy_cost,
        ),
    ]
    for label, detail, rate in costs:
        controls.append(
            line_row(
                [
                    _label(label, detail),
                    _cell(""),
                    _cell(""),
                    _cell(_chf(-round(amount * rate)) if rate is not None else "–", red=True),
                ],
                LABEL_W + 3 * CELL_W + 40,
            )
        )
    if s.crash_windows:
        controls.append(
            ft.Container(
                note(
                    f"When UBS lost more than half in 12 months ({s.crash_windows} windows): UBS "
                    f"{_pct(s.crash_share, signed=True)}, MSCI World "
                    f"{_pct(s.crash_index, signed=True)}; a switch a year before saved "
                    f"{_pct(s.crash_gap)} points, {_chf(round(amount * s.crash_gap), signed=True)} "
                    "on the amount above."
                ),
                width=WIDTH,
                margin=ft.Margin.only(top=6),
            )
        )
    if s.periods:
        width = LABEL_W + 2 * CELL_W + 32
        controls.append(
            header_row(
                [
                    text_cell("By period (window's end)", LABEL_W, muted=True, size=12),
                    text_cell("Switch better", CELL_W, muted=True, right=True, size=12),
                    text_cell("Median gap", CELL_W, muted=True, right=True, size=12),
                ],
                width,
            )
        )
        for p in s.periods:
            controls.append(
                line_row(
                    [
                        _label(f"{p.first_year} to {p.last_year}", f"{p.windows} windows"),
                        _cell(_pct(p.better)),
                        _cell(_pct(p.median_gap, 1, True), red=p.median_gap < 0),
                    ],
                    width,
                )
            )
    return controls


def fetch_history(ctx: AppContext, fetch: FetchMonthly = yahoo_monthly) -> None:
    """Fetch the series and replace the stored ones; nothing is saved if one fails."""
    fetched: dict[str, MonthlyRows] = {}
    for name, (symbol, column) in RISK_SERIES.items():
        rows = fetch(symbol, column)
        if not rows:
            ctx.notify(
                f"No history from Yahoo for {symbol}: check the internet connection. "
                "Nothing was saved.",
                error=True,
            )
            return
        fetched[name] = rows

    def save(repository) -> int:
        return sum(
            repository.replace_market_history(name, rows, "yahoo", date.today())
            for name, rows in fetched.items()
        )

    ctx.change(save, lambda n: f"Price history saved: {len(fetched)} series, {n} months.")


def assumptions_dialog(ctx: AppContext, risk: EmployerRisk) -> None:
    job = risk.job
    rate = text_field(
        "Unemployment pay (% of the insured salary)",
        f"{job.rate * 100:g}",
        helper="Swiss unemployment insurance: usually 70, or 80 with dependent children",
        autofocus=True,
    )
    months = text_field(
        "Months without a job", str(job.months), helper="Usually up to 18 (400 daily allowances)"
    )
    buy = text_field(
        "Cost of buying the ETF (%)",
        f"{risk.buy_cost * 100:g}" if risk.buy_cost is not None else "",
        helper="Brokerage, stamp duty and currency exchange; empty: not counted",
    )

    def save() -> bool:
        percent = parse_decimal((rate.value or "").strip().rstrip("%"), "unemployment pay")
        if not 0 <= percent <= 100:
            raise ValueError("Enter an unemployment pay between 0 and 100 %.")
        text = (months.value or "").strip()
        if not text.isdigit() or not 0 <= int(text) <= 60:
            raise ValueError("Enter a number of months between 0 and 60.")
        cost_text = (buy.value or "").strip().rstrip("%")
        cost = None
        if cost_text:
            value = parse_decimal(cost_text, "cost")
            if not 0 <= value < 10:
                raise ValueError("Enter a cost between 0 and 10 %.")
            cost = str((value / 100).quantize(Decimal("0.00001")))
        stored = json.dumps({"rate": float(percent / 100), "months": int(text)})

        def change(repository) -> bool:
            repository.set_setting(JOB_LOSS_KEY, stored)
            repository.set_setting(BUY_COST_KEY, cost)
            return True

        return ctx.change(change, "Assumptions saved.") is not None

    ctx.form("UBS risk assumptions", [rate, months, buy], save)
