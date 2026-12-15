"""Cash projection screen: the cash account's balance day by day over 12 months, the reserve,
what can be moved out, the upcoming payments, and one-off planned flows
(docs/cash_projection.md)."""

from datetime import date
from typing import Any

import flet as ft

from ..engine.cash_projection import (
    CARD_AVERAGE_MONTHS,
    CARD_DEBIT_DAY,
    CEILING_FACTOR,
    SWEEP_MINIMUM,
    SWEEP_ROUNDING,
    LoanAccountProjection,
    Projection,
)
from ..services import (
    LOAN_ACCOUNT_KEY,
    PROJECTION_ACCOUNT_KEY,
    cash_projection,
    projection_account,
)
from .charts import CATEGORICAL, NEUTRAL, line_chart, section
from .forms import parse_amount, parse_date
from .overview import GRID, SERIES, TEXT_SECONDARY, tile
from .overview_model import format_chf
from .shell import AppContext, dropdown, heading, money_cell, note, text_field

WARN = "#b3261e"
CEILING_COLOR = CATEGORICAL[1]
NO_LOAN_ACCOUNT = "none"


def cash_projection_page(ctx: AppContext) -> list[ft.Control]:
    accounts = ctx.read(
        lambda r: [
            a
            for a in r.list_accounts()
            if a.active and a.side == "asset" and a.account_type in ("cash", "savings")
        ]
    )
    account_id = ctx.read(projection_account)
    controls: list[ft.Control] = [heading("Cash projection")]
    if account_id is None:
        controls.append(note("No cash account yet: add one on the Balance sheet screen."))
        return controls

    picker = dropdown("Account", [(a.id, a.name) for a in accounts], account_id, 320)
    loan_account = ctx.read(lambda r: r.get_setting(LOAN_ACCOUNT_KEY)) or NO_LOAN_ACCOUNT
    loan_picker = dropdown(
        "Account paying the SCPI loan",
        [(NO_LOAN_ACCOUNT, "None (the loan is left out)")]
        + [(a.id, a.name) for a in accounts if a.id != account_id],
        loan_account,
        320,
    )

    def choose(key: str):
        def handler(e: Any) -> None:
            chosen = e.control.value
            value = None if chosen == NO_LOAN_ACCOUNT else chosen
            ctx.change(lambda r: r.set_setting(key, value))

        return handler

    picker.on_select = choose(PROJECTION_ACCOUNT_KEY)
    loan_picker.on_select = choose(LOAN_ACCOUNT_KEY)
    controls.append(ft.Row([picker, loan_picker], spacing=12, wrap=True))
    projection = ctx.read(lambda r: cash_projection(r, account_id))
    if projection is None:
        controls.append(note("This account has no balance yet: set one on Balance sheet."))
        return controls

    controls.append(
        note(
            f"From the balance sheet's snapshot of {projection.start}: "
            f"{format_chf(projection.start_minor)}, to {projection.end}. Update the balance "
            "on Balance sheet for a fresher start."
        )
    )
    controls += _results(projection)
    controls.append(ft.Divider(color=GRID))
    controls += _chart(projection)
    controls.append(ft.Divider(color=GRID))
    controls += _upcoming(projection)
    controls.append(ft.Divider(color=GRID))
    if projection.loan is not None:
        controls += _loan_section(projection.loan)
        controls.append(ft.Divider(color=GRID))
    controls += planned_section(ctx)
    controls.append(ft.Divider(color=GRID))
    controls.append(note(_assumptions(projection)))
    return controls


def _results(p: Projection) -> list[ft.Control]:
    low_day, low = p.lowest
    free = p.free_to_move_minor
    transfers = p.transfers
    tiles = [
        tile("Reserve (one month of outflows)", format_chf(p.reserve_minor), "the floor"),
        tile(
            f"Ceiling ({CEILING_FACTOR:g} x the reserve)",
            format_chf(p.ceiling_minor),
            "for each month's low point",
        ),
        tile("Lowest point", format_chf(low), f"on {low_day}"),
    ]
    if free < 0:
        tiles.append(tile("Top-up needed", format_chf(-free), "to stay above the reserve"))
    elif transfers:
        nxt = transfers[0]
        total = -sum(t.amount_minor for t in transfers)
        tiles.append(
            tile(
                "Next transfer to investments",
                format_chf(-nxt.amount_minor),
                f"on {nxt.day}; {format_chf(total)} over 12 months",
            )
        )
    else:
        tiles.append(tile("Next transfer to investments", "-", "none above the ceiling"))
    controls: list[ft.Control] = [ft.Row(tiles, spacing=12, wrap=True)]
    below = p.first_below_reserve
    if below is not None:
        day, short = below
        zero = p.first_below_zero
        text = (
            f"On {day} the balance falls {format_chf(short)} below the reserve. Add "
            f"{format_chf(-free)} to the account before then."
        )
        if zero is not None:
            text += f" It goes below zero on {zero}."
        controls.append(
            ft.Row(
                [
                    ft.Icon(ft.Icons.WARNING_AMBER, size=18, color=WARN),
                    ft.Text(text, size=13, width=700),
                ],
                spacing=8,
            )
        )
    return controls


def _chart(p: Projection) -> list[ft.Control]:
    controls = section(
        "Projected balance",
        "End-of-day balance, after the planned transfers to investments; dashed: the reserve "
        "(floor) and the ceiling.",
    )
    points = [(float(i), b / 100, f"{d}: {format_chf(b)}") for i, (d, b) in enumerate(p.daily)]
    reserve = [
        (float(i), p.reserve_minor / 100, f"Reserve {format_chf(p.reserve_minor)}")
        for i in (0, len(p.daily) - 1)
    ]
    ceiling = [
        (float(i), p.ceiling_minor / 100, f"Ceiling {format_chf(p.ceiling_minor)}")
        for i in (0, len(p.daily) - 1)
    ]
    labels = {float(i): d.strftime("%b %y") for i, (d, _) in enumerate(p.daily) if d.day == 1}
    controls.append(
        line_chart(
            [
                ("Balance", points, SERIES, False),
                ("Reserve", reserve, NEUTRAL, True),
                ("Ceiling", ceiling, CEILING_COLOR, True),
            ],
            labels,
            height=280,
        )
    )
    return controls


def _upcoming(p: Projection) -> list[ft.Control]:
    controls = section(
        "Upcoming payments", "The next payments out of the account; (est.) marks an estimate."
    )
    controls.append(
        ft.Row(
            [
                ft.Text("Date", width=100, size=12, color=TEXT_SECONDARY),
                ft.Text("Payment", width=280, size=12, color=TEXT_SECONDARY),
                money_cell("Amount", 130, muted=True),
                money_cell("Balance after", 140, muted=True),
            ],
            spacing=8,
        )
    )
    for flow, balance in p.upcoming(20):
        controls.append(
            ft.Row(
                [
                    ft.Text(flow.day.isoformat(), width=100, size=13),
                    ft.Text(flow.label + (" (est.)" if flow.estimated else ""), width=280, size=13),
                    money_cell(format_chf(flow.amount_minor), 130),
                    money_cell(format_chf(balance), 140, muted=balance >= p.reserve_minor),
                ],
                spacing=8,
            )
        )
    return controls


def _loan_section(loan: LoanAccountProjection) -> list[ft.Control]:
    controls = section(
        f"SCPI loan account: {loan.name}",
        f"From its snapshot of {loan.start} ({format_chf(loan.start_minor)}): loan "
        "instalments out, SCPI distributions in (the past year's, repeated). When it would "
        f"fall below one instalment ({format_chf(loan.floor_minor)}), a top-up from the cash "
        "account brings it to one instalment plus the instalments due before the next "
        "distribution, rounded up to CHF 100.",
    )
    ins = sum(f.amount_minor for f in loan.flows if f.amount_minor > 0)
    outs = -sum(f.amount_minor for f in loan.flows if f.amount_minor < 0)
    tops = sum(a for _, a in loan.top_ups)
    controls.append(
        ft.Row(
            [
                tile("Instalments, 12 months", format_chf(outs)),
                tile("SCPI distributions, 12 months", format_chf(ins), "estimated"),
                tile(
                    "Top-ups from the cash account",
                    format_chf(tops),
                    f"{len(loan.top_ups)} transfer(s)",
                ),
            ],
            spacing=12,
            wrap=True,
        )
    )
    for day, amount in loan.top_ups:
        controls.append(
            ft.Row(
                [
                    ft.Text(day.isoformat(), width=100, size=13),
                    ft.Text("Top-up (est.)", width=280, size=13),
                    money_cell(format_chf(amount), 130),
                ],
                spacing=8,
            )
        )
    return controls


def planned_section(ctx: AppContext) -> list[ft.Control]:
    flows = ctx.read(lambda r: r.planned_flows())
    today = date.today()
    controls = section(
        "One-off payments",
        "Known amounts in or out on a date: the final tax bill or refund, an expected "
        "expense, a known refund. Past ones stop counting after their date.",
    )
    controls.append(
        ft.OutlinedButton(
            content="Add one-off payment", icon=ft.Icons.ADD, on_click=lambda _: planned_dialog(ctx)
        )
    )
    for f in flows:
        controls.append(
            ft.Row(
                [
                    ft.Text(
                        f.flow_date.isoformat(),
                        width=100,
                        size=13,
                        color=TEXT_SECONDARY if f.flow_date < today else None,
                    ),
                    ft.Text(f.label, width=280, size=13),
                    money_cell(format_chf(f.signed_minor, signed=True), 130),
                    ft.IconButton(
                        icon=ft.Icons.DELETE_OUTLINE,
                        tooltip="Delete",
                        on_click=lambda _, fid=f.id: ctx.change(
                            lambda r: r.delete_planned_flow(fid), "Deleted."
                        ),
                    ),
                ],
                spacing=8,
            )
        )
    return controls


def planned_dialog(ctx: AppContext) -> None:
    day = text_field("Date (YYYY-MM-DD)", width=200)
    label = text_field("Label (e.g. Tax bill 2026)")
    amount = text_field("Amount (CHF)", width=200)
    direction = dropdown(
        "Direction",
        [("outflow", "Out of the account"), ("inflow", "Into the account")],
        "outflow",
        width=260,
    )

    def save() -> bool:
        when = parse_date(day.value or "")
        cents = parse_amount(amount.value or "", allow_negative=False)
        text = (label.value or "").strip()
        return (
            ctx.change(
                lambda r: r.add_planned_flow(when, text, cents, direction.value or "outflow"),
                f"{text} added.",
            )
            is not None
        )

    ctx.form("Add one-off payment", [day, label, amount, direction], save)


def _assumptions(p: Projection) -> str:
    parts = [
        "Salary: each imported payslip on its pay date, later months at the latest net pay.",
        f"Card bill: a month's card spending is debited on the {CARD_DEBIT_DAY}th of the "
        f"next month; future months at the average of the last {CARD_AVERAGE_MONTHS} "
        f"complete months ({format_chf(p.card_average_minor)}).",
        "Fixed costs on their day of month (Cash flow screen), including the standing orders "
        "of type Saving. The reserve leaves the Saving ones out.",
        f"Transfers to investments: on each payday, the excess of the month's low point over "
        f"the ceiling, limited so that no later day falls below the reserve; only from "
        f"{format_chf(SWEEP_MINIMUM)}, rounded down to {format_chf(SWEEP_ROUNDING)}.",
    ]
    if p.bonus is not None:
        parts.append(
            f"Bonus: {format_chf(p.bonus.extra_minor)} over the usual net pay in month "
            f"{p.bonus.month_number}, as last year."
        )
    return " ".join(parts)
