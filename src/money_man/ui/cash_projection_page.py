"""Cash projection screen: the cash account's balance day by day over 12 months, the reserve,
what can be moved out, the upcoming payments, and the planned payments (one-off or in
instalments; docs/cash_projection.md)."""

from datetime import date
from typing import Any

import flet as ft

from ..engine.cash_projection import (
    CARD_AVERAGE_MONTHS,
    CARD_DEBIT_DAY,
    CEILING_FACTOR,
    SWEEP_MINIMUM,
    SWEEP_ROUNDING,
    Flow,
    LoanAccountProjection,
    PlannedFlow,
    Projection,
    add_months,
)
from ..models.money import amount_text, chart_value
from ..models.month import month_text
from ..services.cash_projection import (
    LOAN_ACCOUNT_KEY,
    PROJECTION_ACCOUNT_KEY,
    cash_projection,
    projection_account,
)
from ..services.spending_pace import SpendingPace, spending_pace
from .charts import line_chart, section
from .forms import parse_amount, parse_date
from .overview import GRID, SERIES, TEXT_SECONDARY, tile
from .overview_model import format_chf
from .shell import AppContext, dropdown, heading, money_cell, note, text_field
from .table_style import (
    ROLE_COLORS,
    badge,
    group_row,
    header_row,
    line_row,
    text_cell,
    title_row,
)
from .theme import FALL

WARN = FALL
INVEST_COLOR = ROLE_COLORS["investment"]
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
    pace = ctx.read(spending_pace)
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
    controls.append(ft.Divider(color=GRID, height=32))
    controls += _chart(projection)
    controls.append(ft.Divider(color=GRID, height=32))
    controls += _months(projection, ctx.read(lambda r: _weights(r, account_id)), ctx.page.update)
    controls.append(ft.Divider(color=GRID, height=32))
    if projection.loan is not None:
        controls += _loan_section(projection.loan)
        controls.append(ft.Divider(color=GRID, height=32))
    controls += planned_section(ctx)
    controls.append(
        ft.Container(
            ft.ExpansionTile(
                title=ft.Text("How this is computed", size=13, color=TEXT_SECONDARY),
                controls=[
                    ft.Container(
                        note(_assumptions(projection, pace)), padding=ft.Padding.only(bottom=8)
                    )
                ],
                tile_padding=ft.Padding.symmetric(horizontal=0),
                dense=True,
            ),
            width=TABLE_W,
            margin=ft.Margin.only(top=16),
        )
    )
    return controls


def _weights(repository, account_id: str) -> list[tuple[str, float]]:
    """The Forecast's allocation of what goes to investments: (account name, weight)."""
    names = {a.id: a.name for a in repository.list_accounts()}
    allocation = repository.forecast_assumptions().allocation
    return [
        (names[k], w)
        for k, w in sorted(allocation.items())
        if w > 0 and k in names and k != account_id
    ]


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


BAND = "#b9cde6"  # from the reserve to the ceiling: where each month's low point should be
MONTH_W, IN_W, OUT_W, INVEST_W, LOW_W = 330, 115, 115, 125, 150
TABLE_W = MONTH_W + IN_W + OUT_W + INVEST_W + LOW_W + 4 * 8 + 16


def _chart(p: Projection) -> list[ft.Control]:
    controls = section(
        "Projected balance",
        "End-of-day balance, after the planned transfers to investments (green dots). The band: "
        f"from the reserve ({format_chf(p.reserve_minor)}, the floor) to the ceiling "
        f"({format_chf(p.ceiling_minor)}), where each month's low point should land.",
    )
    points = [
        (float(i), chart_value(b), f"{d}: {format_chf(b)}") for i, (d, b) in enumerate(p.daily)
    ]
    index = {d: float(i) for i, (d, _) in enumerate(p.daily)}
    labels = {float(i): d.strftime("%b %y") for i, (d, _) in enumerate(p.daily) if d.day == 1}
    controls.append(
        line_chart(
            [("Balance", points, SERIES, False)],
            labels,
            height=280,
            band=(chart_value(p.reserve_minor), chart_value(p.ceiling_minor), BAND),
            markers={index[t.day]: INVEST_COLOR for t in p.transfers if t.day in index},
        )
    )
    return controls


def _split(amount: int, weights: list[tuple[str, float]]) -> list[tuple[str, int]]:
    """``amount`` across the forecast's allocation; the rounding rest goes to the last."""
    total = sum(w for _, w in weights)
    out: list[tuple[str, int]] = []
    left = amount
    for i, (name, weight) in enumerate(weights):
        part = left if i == len(weights) - 1 else round(amount * weight / total)
        out.append((name, part))
        left -= part
    return out


def _months(p: Projection, weights: list[tuple[str, float]], refresh) -> list[ft.Control]:
    """Each month: money in, out, to investments and the lowest balance; a click opens its
    payments (the first month is open)."""
    controls: list[ft.Control] = [
        title_row("Payments by month", [], TABLE_W),
        ft.Container(
            note(
                "Click a month for its payments, with the balance after each; (est.) marks an "
                "estimate. A transfer to investments is split by the Forecast's allocation."
            ),
            width=TABLE_W,
        ),
        header_row(
            [
                text_cell("Month", MONTH_W, muted=True, size=12),
                text_cell("In", IN_W, muted=True, right=True, size=12),
                text_cell("Out", OUT_W, muted=True, right=True, size=12),
                text_cell("To investments", INVEST_W, muted=True, right=True, size=12),
                text_cell("Lowest balance", LOW_W, muted=True, right=True, size=12),
            ],
            TABLE_W,
        ),
    ]
    balance_on = dict(p.daily)
    months: dict[str, list[Flow]] = {}
    for flow in sorted(p.flows, key=lambda f: f.day):
        months.setdefault(month_text(flow.day), []).append(flow)
    lows: dict[str, tuple[date, int]] = {}
    for day, balance in p.daily:
        key = month_text(day)
        if key not in lows or balance < lows[key][1]:
            lows[key] = (day, balance)
    for n, (key, flows) in enumerate(months.items()):
        ins = sum(f.amount_minor for f in flows if f.amount_minor > 0)
        outs = sum(f.amount_minor for f in flows if f.amount_minor < 0 and f.kind != "invest")
        invest = -sum(f.amount_minor for f in flows if f.kind == "invest")
        low_day, low = lows.get(key, (flows[0].day, balance_on.get(flows[0].day, 0)))
        short = low < p.reserve_minor
        rows: list[ft.Control] = []
        for f in flows:
            amount = format_chf(f.amount_minor, signed=True)
            after = balance_on.get(f.day, 0)
            rows.append(
                line_row(
                    [
                        text_cell(
                            f"{f.day.strftime('%d')}  {f.label}"
                            + (" (est.)" if f.estimated else ""),
                            MONTH_W - 22,
                            size=12,
                        ),
                        money_cell(amount if f.amount_minor > 0 else "", IN_W),
                        money_cell(
                            amount if f.amount_minor < 0 and f.kind != "invest" else "", OUT_W
                        ),
                        money_cell(amount if f.kind == "invest" else "", INVEST_W),
                        ft.Container(
                            ft.Text(
                                format_chf(after),
                                size=12,
                                color=WARN if after < p.reserve_minor else TEXT_SECONDARY,
                                text_align=ft.TextAlign.RIGHT,
                            ),
                            width=LOW_W,
                            alignment=ft.Alignment.CENTER_RIGHT,
                        ),
                    ],
                    TABLE_W,
                    indent=22,
                )
            )
            if f.kind == "invest" and weights:
                parts = _split(-f.amount_minor, weights)
                for name, part in sorted(parts, key=lambda np: -np[1]):
                    rows.append(
                        line_row(
                            [
                                text_cell(f"→ {name}", MONTH_W - 44, muted=True, size=11),
                                text_cell("", IN_W + OUT_W + 8),
                                money_cell(format_chf(part), INVEST_W, muted=True),
                            ],
                            TABLE_W,
                            indent=44,
                        )
                    )
        inside = ft.Column(rows, spacing=0, visible=n == 0)
        chevron = ft.Icon(
            ft.Icons.EXPAND_MORE if n == 0 else ft.Icons.CHEVRON_RIGHT,
            size=16,
            color=TEXT_SECONDARY,
        )

        def toggle(_, inside=inside, chevron=chevron) -> None:
            inside.visible = not inside.visible
            chevron.icon = ft.Icons.EXPAND_MORE if inside.visible else ft.Icons.CHEVRON_RIGHT
            refresh()

        first_day = flows[0].day
        head = group_row(
            [
                ft.Row(
                    [chevron, text_cell(first_day.strftime("%B %Y"), MONTH_W - 22, bold=True)],
                    spacing=6,
                    width=MONTH_W,
                ),
                money_cell(format_chf(ins) if ins else "–", IN_W),
                money_cell(format_chf(outs) if outs else "–", OUT_W),
                money_cell(format_chf(invest) if invest else "–", INVEST_W),
                ft.Container(
                    ft.Text(
                        f"{format_chf(low)} on {low_day.strftime('%d')}",
                        size=13,
                        weight=ft.FontWeight.W_600,
                        color=WARN if short else None,
                        text_align=ft.TextAlign.RIGHT,
                    ),
                    width=LOW_W,
                    alignment=ft.Alignment.CENTER_RIGHT,
                ),
            ],
            TABLE_W,
        )
        assert isinstance(head, ft.Container)
        head.on_click = toggle
        head.tooltip = "Show or hide the month's payments"
        controls += [head, inside]
    return controls


def _loan_section(loan: LoanAccountProjection) -> list[ft.Control]:
    controls: list[ft.Control] = [
        title_row(f"SCPI loan account: {loan.name}", [], TABLE_W),
        ft.Container(
            note(
                f"From its snapshot of {loan.start} ({format_chf(loan.start_minor)}): loan "
                "instalments out, SCPI distributions in (the past year's, repeated). When it "
                f"would fall below one instalment ({format_chf(loan.floor_minor)}), a top-up "
                "from the cash account brings it to one instalment plus the instalments due "
                "before the next distribution, rounded up to CHF 100."
            ),
            width=TABLE_W,
        ),
    ]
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
    if loan.top_ups:
        controls.append(
            header_row(
                [
                    text_cell("Top-up (est.)", MONTH_W, muted=True, size=12),
                    text_cell("Amount", IN_W, muted=True, right=True, size=12),
                ],
                MONTH_W + IN_W + 24,
            )
        )
    for day, amount in loan.top_ups:
        controls.append(
            line_row(
                [
                    text_cell(day.isoformat(), MONTH_W, size=12),
                    money_cell(format_chf(amount), IN_W),
                ],
                MONTH_W + IN_W + 24,
            )
        )
    return controls


PLAN_LABEL_W, PLAN_INFO_W, PLAN_AMOUNT_W, PLAN_MENU_W = 360, 303, 140, 40
PLAN_W = PLAN_LABEL_W + PLAN_INFO_W + PLAN_AMOUNT_W + PLAN_MENU_W + 3 * 8 + 16
EVERY = {"1": "Monthly", "3": "Quarterly", "12": "Yearly"}


def planned_section(ctx: AppContext) -> list[ft.Control]:
    """Known payments not in the fixed costs: a one-off, or a plan of instalments."""
    flows = ctx.read(lambda r: r.planned_flows())
    today = date.today()
    controls: list[ft.Control] = [
        title_row(
            "Planned payments",
            [
                ft.OutlinedButton(
                    content="Add planned payment",
                    icon=ft.Icons.ADD,
                    on_click=lambda _: planned_dialog(ctx),
                )
            ],
            PLAN_W,
        ),
        ft.Container(
            note(
                "Known payments that are not fixed costs: a final tax bill, a refund, a course "
                "paid in instalments. Counted in this projection and the forecast, never in the "
                "Cash flow statement. Past payments stop counting after their date. The big "
                "spending you choose is recorded in Finance, Projects, and shown here."
            ),
            width=PLAN_W,
        ),
    ]
    plans: dict[str, list[PlannedFlow]] = {}
    for f in flows:
        plans.setdefault(f.plan_id or f.id, []).append(f)

    # Plans still running first (by their next payment), then the finished ones.
    def order(members: list[PlannedFlow]) -> tuple[bool, date]:
        ahead = [f.flow_date for f in members if f.flow_date >= today]
        return (not ahead, min(ahead) if ahead else members[-1].flow_date)

    for members in sorted(plans.values(), key=order):
        controls += _plan_rows(ctx, members, today)
    return controls


def open_project(ctx: AppContext) -> None:
    """The Finance screen on its Projects tab."""
    from .finance_page import go_to  # it imports this package's screens

    go_to(ctx, "Finance", "Projects")


def _plan_rows(ctx: AppContext, members: list[PlannedFlow], today: date) -> list[ft.Control]:
    """A project's payments are only shown: they are changed in the project."""
    first = members[0]
    from_project = first.project_id is not None
    plan_id = first.plan_id or first.id
    total = sum(f.signed_minor for f in members)
    left = [f for f in members if (not f.paid if from_project else f.flow_date >= today)]
    done = not left
    menu = [
        ft.PopupMenuItem(
            content="Mark as certain" if first.estimated else "Mark as estimated",
            icon=ft.Icons.RULE,
            on_click=lambda _: ctx.change(
                lambda r: r.set_plan_estimated(plan_id, not first.estimated), "Saved."
            ),
        ),
        ft.PopupMenuItem(),
        ft.PopupMenuItem(
            content="Delete" if len(members) == 1 else "Delete the plan",
            icon=ft.Icons.DELETE_OUTLINE,
            on_click=lambda _: ctx.confirm(
                f"Delete {first.label}?",
                f"Its {len(members)} payment(s) are removed from the projection and the forecast."
                if len(members) > 1
                else "It is removed from the projection and the forecast.",
                lambda: ctx.change(lambda r: r.delete_planned_plan(plan_id), "Deleted."),
                "Delete",
            ),
        ),
    ]
    if first.direction == "outflow":
        menu.insert(
            1,
            ft.PopupMenuItem(
                content="Make it a project",
                icon=ft.Icons.FLAG_OUTLINED,
                on_click=lambda _: ctx.change(
                    lambda r: r.project_from_plan(plan_id),
                    f"{first.label} is now in Finance, Projects.",
                ),
            ),
        )
    if from_project:
        menu = [
            ft.PopupMenuItem(
                content="Open the project",
                icon=ft.Icons.ARROW_FORWARD,
                on_click=lambda _: open_project(ctx),
            )
        ]
    elif len(members) == 1:
        menu.insert(
            0,
            ft.PopupMenuItem(
                content="Change date or amount",
                icon=ft.Icons.EDIT_OUTLINED,
                on_click=lambda _: payment_dialog(ctx, first),
            ),
        )
    name: list[ft.Control] = [
        ft.Text(
            first.label,
            size=13,
            weight=ft.FontWeight.W_600,
            color=TEXT_SECONDARY if done else None,
            no_wrap=True,
        )
    ]
    if from_project:
        name.append(badge("from Projects", "Changed in Finance, Projects"))
    elif first.estimated:
        name.append(badge("estimated"))
    if len(members) == 1:
        info = first.flow_date.isoformat()
    else:
        info = (
            f"{len(members)} payments, {len(left)} left"
            if left
            else f"{len(members)} payments, all paid"
        )
    menu_button = ft.Container(
        ft.PopupMenuButton(
            items=menu,
            icon=ft.Icons.MORE_VERT,
            icon_size=16,
            icon_color=TEXT_SECONDARY,
            tooltip="Change",
            padding=0,
        ),
        width=PLAN_MENU_W,
        height=24,
    )
    chevron = ft.Icon(ft.Icons.CHEVRON_RIGHT, size=16, color=TEXT_SECONDARY)
    if len(members) == 1:
        chevron.opacity = 0  # nothing to open: keeps the labels aligned
    head = group_row(
        [
            ft.Row([chevron, *name], spacing=6, width=PLAN_LABEL_W),
            text_cell(info, PLAN_INFO_W, muted=True, size=12),
            money_cell(format_chf(total, signed=True), PLAN_AMOUNT_W, bold=True, muted=done),
            menu_button,
        ],
        PLAN_W,
    )
    if len(members) == 1:
        return [head]
    inside = ft.Column(
        [
            line_row(
                [
                    text_cell(
                        f"{f.flow_date} · {f.number} of {f.count}",
                        PLAN_LABEL_W - 22,
                        muted=True,
                        size=12,
                    ),
                    text_cell(
                        "paid"
                        if f not in left
                        else "to confirm in Projects"
                        if f.flow_date < today
                        else "",
                        PLAN_INFO_W,
                        muted=True,
                        size=12,
                    ),
                    money_cell(
                        format_chf(f.signed_minor, signed=True),
                        PLAN_AMOUNT_W,
                        muted=f.flow_date < today,
                    ),
                    ft.Container(
                        ft.IconButton(
                            icon=ft.Icons.EDIT_OUTLINED,
                            icon_size=16,
                            icon_color=TEXT_SECONDARY,
                            visual_density=ft.VisualDensity.COMPACT,
                            padding=0,
                            tooltip="Change this payment's date or amount",
                            on_click=lambda _, f=f: payment_dialog(ctx, f),
                            visible=not from_project,
                        ),
                        width=PLAN_MENU_W,
                        height=24,
                    ),
                ],
                PLAN_W,
                indent=22,
            )
            for f in members
        ],
        spacing=0,
        visible=False,
    )

    def toggle(_) -> None:
        inside.visible = not inside.visible
        chevron.icon = ft.Icons.EXPAND_MORE if inside.visible else ft.Icons.CHEVRON_RIGHT
        ctx.page.update()

    assert isinstance(head, ft.Container)
    head.on_click = toggle
    head.tooltip = "Show or hide the payments"
    return [head, inside]


def planned_dialog(ctx: AppContext) -> None:
    label = text_field("Label (e.g. Private Pilot License, Tax bill 2026)", autofocus=True)
    direction = dropdown(
        "Direction",
        [("outflow", "Out of the account"), ("inflow", "Into the account")],
        "outflow",
        width=260,
    )
    amount = text_field("Amount each time (CHF)", width=200)
    day = text_field("First date (YYYY-MM-DD)", width=200)
    count = text_field("Number of payments", "1", width=200, helper="1: a one-off payment")
    every = dropdown("How often", list(EVERY.items()), "1", width=200)
    estimated = ft.Checkbox(label="Estimated: the amounts may still change", value=False)

    def save() -> bool:
        when = parse_date(day.value or "")
        cents = parse_amount(amount.value or "", allow_negative=False)
        text = (label.value or "").strip()
        try:
            n = int((count.value or "1").strip())
        except ValueError:
            raise ValueError("The number of payments must be a whole number.") from None
        months = int(every.value or "1")
        last = add_months(when, (n - 1) * months)
        summary = (
            f"{text} added."
            if n == 1
            else f"{text}: {n} payments, {format_chf(n * cents)} from {when} to {last}."
        )
        return (
            ctx.change(
                lambda r: r.add_planned_plan(
                    when,
                    text,
                    cents,
                    direction.value or "outflow",
                    n,
                    months,
                    bool(estimated.value),
                ),
                summary,
            )
            is not None
        )

    ctx.form(
        "Add planned payment",
        [
            label,
            direction,
            ft.Row([amount, day], spacing=12),
            ft.Row([count, every], spacing=12),
            estimated,
            note("Total: the amount times the number of payments. Change one payment later."),
        ],
        save,
    )


def payment_dialog(ctx: AppContext, flow: PlannedFlow) -> None:
    """Change one payment: its date or its amount (once the schedule is known)."""
    day = text_field("Date (YYYY-MM-DD)", flow.flow_date.isoformat(), width=200)
    amount = text_field("Amount (CHF)", amount_text(flow.amount_minor), width=200)

    def save() -> bool:
        when = parse_date(day.value or "")
        cents = parse_amount(amount.value or "", allow_negative=False)
        return (
            ctx.change(lambda r: r.update_planned_flow(flow.id, when, cents), "Payment saved.")
            is not None
        )

    opened: list[ft.AlertDialog] = []
    extra: list[ft.Control] = []
    if flow.count > 1:

        def delete(_: Any) -> None:
            ctx.close(opened[0])
            ctx.change(lambda r: r.delete_planned_flow(flow.id), "Payment deleted.")

        extra = [
            ft.TextButton(content="Delete this payment", icon=ft.Icons.DELETE, on_click=delete)
        ]
    title = flow.title if flow.count > 1 else flow.label
    opened.append(ctx.form(title, [day, amount], save, extra))


def _card_note(p: Projection, pace: SpendingPace | None) -> str:
    amount = format_chf(p.card_average_minor)
    if pace is None:
        return f"at the average of the last {CARD_AVERAGE_MONTHS} complete months ({amount})"
    return f"from January {pace.year} at {amount}, from {pace.text} (cards and Revolut)"


def _assumptions(p: Projection, pace: SpendingPace | None = None) -> str:
    parts = [
        "Salary: each imported payslip on its pay date, later months at the latest net pay.",
        f"Card bill: a month's card spending is debited on the {CARD_DEBIT_DAY}th of the "
        f"next month; future months {_card_note(p, pace)}.",
        "Fixed costs on their day of month (Cash flow screen), including the standing orders "
        "of type Saving. The reserve leaves the Saving ones out.",
        f"Transfers to investments: on each payday, the excess of the month's low point over "
        f"the ceiling, limited so that no later day falls below the reserve; only from "
        f"{format_chf(SWEEP_MINIMUM)}, rounded down to {format_chf(SWEEP_ROUNDING)}.",
    ]
    if p.bonus is not None:
        parts.append(
            f"Bonus: {format_chf(p.bonus.extra_minor)} over the usual net pay in month "
            f"{p.bonus.month_number}, as last year"
            + (
                " (before income tax, which is now a cost of its own)."
                if p.bonus.before_tax
                else "."
            )
        )
    return " ".join(parts)
