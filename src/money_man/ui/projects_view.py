"""The Finance screen's Projects section (Phase 5d slice 8, docs/finance.md): each project
with its payments, or a home purchase with the banks' test, and what it changes."""

from collections.abc import Callable
from dataclasses import replace
from datetime import date
from typing import Any

import flet as ft

from ..engine.budget import TransactionRow
from ..engine.projects import (
    CARD,
    CONSIDERING,
    DECIDED,
    DROPPED,
    HOME,
    SPENDING,
    TRANSFER,
    HomePlan,
    Payment,
    Project,
    instalments,
    shift,
    spread,
)
from ..models.money import amount_text
from ..services.projects import (
    ProjectView,
    lines_for,
    own_money_accounts,
    project_views,
    yearly_rent,
)
from ..services.trips import trips_view
from .forms import parse_amount, parse_date
from .freedom_view import WIDTH, chf, francs, reached_text, signed
from .link_field import load_links
from .overview import tile
from .revolut_dialog import trips_dialog
from .shell import AppContext, dropdown, note, other_action, subheading, text_field
from .table_style import badge, header_row, line_row, text_cell
from .theme import FALL, GRID, OK, TEXT_SECONDARY
from .trips_view import trips_ahead, trips_done

OPEN_KEY = "projects_open"  # the projects whose payments are all shown
STATUS = {CONSIDERING: "Being considered", DECIDED: "Decided", DROPPED: "Dropped"}
SHOWN = 3  # the payments to come shown before "Show all"
PAYMENT_COLUMNS = (50, 95, 95, 95, 417, 40)  # paid, date, planned, actual, words, edit
EFFECT_COLUMNS = (330, 170, 170)
SOURCE_COLUMNS = (330, 170, 170, 90)
EVERY = {"1": "Monthly", "3": "Quarterly", "12": "Yearly"}


def _tiles(boxes: list[tuple[str, str, str, str | None]]) -> ft.Control:
    return ft.Row(
        [
            tile(title, value, detail, width=203, border=border or GRID)
            for title, value, detail, border in boxes
        ],
        spacing=12,
        wrap=True,
    )


def _header(titles: tuple[str, ...], widths: tuple[int, ...]) -> ft.Control:
    return header_row(
        [
            text_cell(t, w, muted=True, size=12, right=i > 0)
            for i, (t, w) in enumerate(zip(titles, widths, strict=True))
        ],
        WIDTH,
    )


def _line(cells: tuple[str, ...], widths: tuple[int, ...]) -> ft.Control:
    return line_row(
        [text_cell(t, w, right=i > 0) for i, (t, w) in enumerate(zip(cells, widths, strict=True))],
        WIDTH,
    )


# --- The payments --------------------------------------------------------------------------


def _save(ctx: AppContext, project: Project, payments: list[Payment], message: str) -> bool:
    return (
        ctx.change(lambda r: r.save_project_payments(project.id, payments) or True, message)
        is not None
    )


def payment_form(ctx: AppContext, view: ProjectView, payment: Payment) -> None:
    day = text_field("Date (YYYY-MM-DD)", payment.day.isoformat(), 200)
    amount = text_field("Amount (CHF)", amount_text(payment.amount_minor), 200)
    words = text_field("Note", payment.note, 412)

    def save() -> bool:
        new = replace(
            payment,
            day=parse_date(day.value or ""),
            amount_minor=parse_amount(amount.value or "", allow_negative=False),
            note=(words.value or "").strip(),
        )
        lines = [new if p.id == payment.id else p for p in view.payments]
        return _save(ctx, view.project, lines, "Payment saved.")

    opened: list[ft.AlertDialog] = []

    def delete(_: Any) -> None:
        ctx.close(opened[0])
        lines = [p for p in view.payments if p.id != payment.id]
        _save(ctx, view.project, lines, "Payment deleted.")

    extra: list[ft.Control] = [
        ft.TextButton(content="Delete this payment", icon=ft.Icons.DELETE, on_click=delete)
    ]
    fields: list[ft.Control] = [ft.Row([day, amount], spacing=12), words]
    opened.append(ctx.form(view.project.name, fields, save, extra))


def add_form(ctx: AppContext, view: ProjectView) -> None:
    day = text_field("First date (YYYY-MM-DD)", width=200)
    amount = text_field("Amount each time (CHF)", width=200)
    count = text_field("Number of payments", "1", 200)
    every = dropdown("How often", list(EVERY.items()), "1", 200)
    words = text_field("Note", "", 412)

    def save() -> bool:
        new = instalments(
            parse_date(day.value or ""),
            parse_amount(amount.value or "", allow_negative=False),
            _whole(count, "Number of payments"),
            int(every.value or "1"),
            (words.value or "").strip(),
        )
        return _save(ctx, view.project, [*view.payments, *new], f"{len(new)} payment(s) added.")

    ctx.form(
        f"{view.project.name}: add payments",
        [
            ft.Row([day, amount], spacing=12),
            ft.Row([count, every], spacing=12),
            words,
            note("Each payment can be changed on its own afterwards."),
        ],
        save,
    )


def _whole(field: ft.TextField, name: str) -> int:
    try:
        return int((field.value or "").strip())
    except ValueError:
        raise ValueError(f"{name}: enter a whole number.") from None


def several_form(ctx: AppContext, view: ProjectView) -> None:
    """Move what is left, or spread it over another number of payments."""
    left = [p for p in view.payments if not p.paid]
    months = text_field("Move by (months, - to bring forward)", "0", 412)
    count = text_field("Spread over (number of payments)", str(len(left)), 200)
    total = text_field("Amount left (CHF)", amount_text(sum(p.amount_minor for p in left)), 200)

    def save() -> bool:
        lines = list(view.payments)
        n = _whole(count, "Spread over")
        amount = parse_amount(total.value or "", allow_negative=False)
        if n != len(left) or amount != sum(p.amount_minor for p in left):
            lines = spread(lines, n, amount)
        lines = shift(lines, _whole(months, "Move by"))
        return _save(ctx, view.project, lines, "Payments changed.")

    ctx.form(
        f"{view.project.name}: change the payments left",
        [
            months,
            ft.Row([count, total], spacing=12),
            note(
                "The payments already made stay as they are. Another number or amount makes the "
                "ones left equal and monthly, from the first of them."
            ),
        ],
        save,
    )


def paid_form(ctx: AppContext, view: ProjectView, payment: Payment) -> None:
    """How a payment was made: by transfer, or by a card or Revolut line that takes its place,
    so that it is counted once."""
    lines, names = ctx.read(
        lambda r: (lines_for(r, payment), {a.id: a.name for a in r.list_accounts()})
    )
    choices = [
        ft.Radio(
            value=t.id,
            label=f"{t.transaction_date:%d.%m.%Y}  {names.get(t.account_id, '?')}  "
            f"{t.description[:40]}  {amount_text(t.amount_minor)}",
        )
        for t in lines
    ]
    start = payment.method or None
    group = ft.RadioGroup(
        content=ft.Column(
            [
                ft.Radio(value=TRANSFER, label="By bank transfer"),
                *([note("By card or Revolut, with this line:")] if choices else []),
                *choices,
                ft.Radio(
                    value=CARD,
                    label="By card or Revolut: the line is "
                    + ("not in this list" if choices else "not imported yet"),
                ),
            ],
            tight=True,
            spacing=2,
        ),
        value=start,
    )

    def save() -> bool:
        how = group.value
        if not how:
            raise ValueError("Choose how it was paid.")
        if how in (TRANSFER, CARD):
            done = ctx.change(
                lambda r: r.tick_payment(view.project.id, payment.id, how) or True,
                "Payment ticked."
                if how == TRANSFER
                else "Payment ticked: waiting for its card line.",
            )
        else:
            done = ctx.change(
                lambda r: r.set_project(how, view.project.id, payment.id) or True,
                "The line takes the place of the planned payment: counted once.",
            )
        return done is not None

    dialog = ctx.form(
        f"{view.project.name}: how did you pay?",
        [
            ft.Text(
                f"{payment.day:%d.%m.%Y}, {chf(payment.amount_minor)}"
                + (f", {payment.note}" if payment.note else "")
            ),
            group,
            note(
                "Your UBS transfers are not imported, so the tick counts them. A card or Revolut "
                "payment is on a statement: its line then counts instead of the planned amount."
            ),
        ],
        save,
    )
    if isinstance(dialog.content, ft.Column):
        dialog.content.width = 600
        ctx.page.update()


def _extra_row(t: TransactionRow) -> ft.Control:
    """A bank line of the project that was not planned."""
    words = f"not planned · {t.description}"
    return line_row(
        [
            text_cell("", PAYMENT_COLUMNS[0]),
            text_cell(f"{t.transaction_date:%d.%m.%Y}", PAYMENT_COLUMNS[1], muted=True),
            text_cell("–", PAYMENT_COLUMNS[2], right=True, muted=True),
            text_cell(francs(-t.signed_minor), PAYMENT_COLUMNS[3], right=True, muted=True),
            ft.Container(
                text_cell(words, PAYMENT_COLUMNS[4] - 16, size=12),
                padding=ft.Padding.only(left=16),
                width=PAYMENT_COLUMNS[4],
            ),
            text_cell("", PAYMENT_COLUMNS[5]),
        ],
        WIDTH,
    )


def _payment_row(ctx: AppContext, view: ProjectView, p: Payment) -> ft.Control:
    late = p.to_confirm(view.today) and view.project.status == DECIDED

    def tick(e: Any) -> None:
        if not e.control.value:
            ctx.change(lambda r: r.tick_payment(view.project.id, p.id, None), "Unticked.")
            return
        e.control.value = False  # as stored, until the answer is saved
        ctx.page.update()
        if p.day > view.today:
            ctx.notify(
                "This payment is in the future: change its date to the day it was paid, then "
                "tick it.",
                error=True,
            )
            return
        paid_form(ctx, view, p)

    said = "to confirm: paid?" if late else "waiting for the card line" if p.waiting else ""
    if p.line_id:
        said = p.line_text
    elif p.paid and p.method == TRANSFER:
        said = "transfer"
    words = " · ".join(t for t in (said, p.note) if t)
    cell = text_cell(
        words, PAYMENT_COLUMNS[4] - 16, size=12, color=FALL if late or p.waiting else None
    )
    return line_row(
        [
            ft.Container(
                ft.Checkbox(
                    value=p.paid,
                    on_change=tick,
                    visual_density=ft.VisualDensity.COMPACT,
                    tooltip="Paid",
                ),
                width=PAYMENT_COLUMNS[0],
                height=24,
                alignment=ft.Alignment.CENTER_LEFT,
            ),
            text_cell(f"{p.day:%d.%m.%Y}", PAYMENT_COLUMNS[1], muted=p.paid),
            text_cell(francs(p.amount_minor), PAYMENT_COLUMNS[2], right=True, muted=p.paid),
            text_cell(
                francs(p.cost_minor) if p.paid and not p.waiting else "–",
                PAYMENT_COLUMNS[3],
                right=True,
                muted=True,
            ),
            ft.Container(
                cell,
                padding=ft.Padding.only(left=16),
                width=PAYMENT_COLUMNS[4],
                tooltip="Choose its line" if p.waiting else words or None,
                on_click=(lambda _: paid_form(ctx, view, p)) if p.waiting else None,
            ),
            ft.Container(
                ft.IconButton(
                    icon=ft.Icons.EDIT_OUTLINED,
                    icon_size=16,
                    icon_color=TEXT_SECONDARY,
                    visual_density=ft.VisualDensity.COMPACT,
                    padding=0,
                    tooltip="Change this payment",
                    on_click=lambda _: payment_form(ctx, view, p),
                ),
                width=PAYMENT_COLUMNS[5],
                height=24,
            ),
        ],
        WIDTH,
    )


def payments_table(ctx: AppContext, view: ProjectView) -> list[ft.Control]:
    opened: set[str] = ctx.state.extra.setdefault(OPEN_KEY, set())
    everything = view.project.id in opened
    ahead = [p for p in view.payments if not p.paid and p not in view.to_confirm]
    shown = list(view.payments) if everything else [*view.waiting, *view.to_confirm, *ahead[:SHOWN]]
    extra = view.extra if everything else ()
    found: list[ft.Control] = []
    if shown or extra:
        cells = [
            text_cell(t, w, muted=True, size=12, right=i > 1)
            for i, (t, w) in enumerate(
                zip(("Paid", "Date", "Planned", "Actual"), PAYMENT_COLUMNS, strict=False)
            )
        ]
        found.append(header_row(cells, WIDTH))
        rows = [(p.day, _payment_row(ctx, view, p)) for p in shown]
        rows += [(t.transaction_date, _extra_row(t)) for t in extra]
        found += [row for _, row in sorted(rows, key=lambda x: x[0])]

    def toggle(_: Any) -> None:
        opened.symmetric_difference_update({view.project.id})
        ctx.render()

    buttons: list[ft.Control] = []
    count = len(view.payments) + len(view.extra)
    if everything or len(shown) < count:
        text = "Show less" if everything else f"Show all ({count})"
        buttons.append(ft.TextButton(content=text, on_click=toggle))
    buttons.append(
        ft.TextButton(
            content="Add payments", icon=ft.Icons.ADD, on_click=lambda _: add_form(ctx, view)
        )
    )
    if any(not p.paid for p in view.payments):
        buttons.append(
            ft.TextButton(
                content="Change the ones left",
                icon=ft.Icons.TUNE,
                on_click=lambda _: several_form(ctx, view),
            )
        )
    found.append(ft.Row(buttons, spacing=8, wrap=True))
    return found


# --- One project ---------------------------------------------------------------------------


def _without_with(rows: list[tuple[str, str, str]]) -> list[ft.Control]:
    if not rows:
        return []
    return [
        _header(("Effect, Baseline", "Without", "With"), EFFECT_COLUMNS),
        *(_line(row, EFFECT_COLUMNS) for row in rows),
    ]


def spending_controls(ctx: AppContext, view: ProjectView) -> list[ft.Control]:
    project, total = view.project, view.total_minor
    if project.budget_minor is None:
        budget, border = "no budget set", None
    else:
        gap = total - project.budget_minor
        budget = f"{francs(abs(gap))} {'over' if gap > 0 else 'under'} the budget"
        border = FALL if gap > 0 else OK
    year = view.next.day.year if view.next else view.today.year
    in_year = sum(p.cost_minor for p in view.payments if p.day.year == year)
    in_year -= sum(t.signed_minor for t in view.extra if t.transaction_date.year == year)
    late = sum(p.amount_minor for p in view.to_confirm) if project.status == DECIDED else 0
    last = max((p.day for p in view.payments), default=None)
    boxes = [
        (
            "Total",
            chf(total),
            f"{budget}; planned {francs(view.planned_minor)}"
            if total != view.planned_minor
            else budget,
            border,
        ),
        (
            "Paid so far",
            chf(view.paid_minor),
            f"{francs(late)} to confirm" if late else f"{francs(total - view.paid_minor)} left",
            FALL if late else None,
        ),
        (
            f"In {year}",
            chf(in_year),
            f"{len(view.payments) + len(view.extra)} payments in all",
            None,
        ),
        (
            "Last payment",
            f"{last:%m.%Y}" if last else "–",
            f"next: {view.next.day:%d.%m.%Y}" if view.next else "none to come",
            None,
        ),
    ]
    rows = []
    effect = view.spending
    if effect is not None:
        if effect.net_worth:
            a, b = effect.net_worth
            rows.append((f"Net worth, end {effect.year} (with the growth lost)", chf(a), chf(b)))
        if effect.lowest_cash:
            a, b = effect.lowest_cash
            rows.append(("Lowest cash balance, next 12 months", chf(a), chf(b)))
    return [_tiles(boxes), *payments_table(ctx, view), *_without_with(rows)]


def home_controls(view: ProjectView) -> list[ft.Control]:
    plan, effect = view.project.home, view.home
    if plan is None:
        return []
    share, largest = plan.test_share, plan.largest_price_minor
    fails = share is not None and share > plan.limit
    boxes = [
        ("Price", chf(plan.price_minor), f"in {plan.year}", None),
        (
            "Own money needed",
            chf(plan.needed_minor),
            f"{plan.own_share * 100:g} % and {plan.costs_share * 100:g} % of costs",
            None,
        ),
        ("Mortgage", chf(plan.mortgage_minor), f"{100 - plan.own_share * 100:g} % of it", None),
        (
            "Banks' test",
            "–" if share is None else f"{share * 100:.0f} % of income",
            f"limit: {plan.limit * 100:.0f} %",
            None if share is None else FALL if fails else OK,
        ),
    ]
    found: list[ft.Control] = [_tiles(boxes)]
    if effect is None:
        return found
    if effect.sources:
        found.append(
            _header(("Own money, today's balances", "Available", "Used", "Left"), SOURCE_COLUMNS)
        )
        for s in effect.sources:
            cells = (s.name, s.available_minor, s.used_minor, s.available_minor - s.used_minor)
            found.append(_line((cells[0], *(francs(c) for c in cells[1:])), SOURCE_COLUMNS))
    if effect.missing_minor:
        found.append(
            ft.Text(
                f"{chf(effect.missing_minor)} of own money is missing"
                + (" with these accounts." if effect.sources else ": tick accounts in Edit."),
                size=12,
                color=FALL,
            )
        )
    rows = []
    if effect.monthly:
        rows.append(("Cost a month: the rent, the home", *(chf(m) for m in effect.monthly)))
    if effect.net_worth:
        rows.append((f"Net worth, end {effect.year}", *(chf(m) for m in effect.net_worth)))
    if effect.freedom:
        now, then = effect.freedom
        rows.append(("Freedom reached", reached_text(now), reached_text(then)))
        rows.append(
            (
                f"Freedom, end {now.inputs.target.year}: ahead (+) or short (-)",
                signed(now.gap_minor),
                signed(then.gap_minor),
            )
        )
    found += _without_with([(a, b, c) for a, b, c in rows])
    text = (
        f"The banks' test: {plan.test_rate * 100:g} % of interest, {plan.upkeep * 100:g} % of the "
        "price for upkeep and the mortgage paid down to two thirds of the price in 15 years, over "
        "the gross income. These are usual figures: each bank has its own."
    )
    if largest:
        text += (
            f" With them, the largest price that passes is about {chf(largest // 100_00 * 100_00)}."
        )
    found.append(note(text))
    text = (
        "Half of a 20 % down payment at most comes from the pension fund, and none of the costs; "
        "a withdrawal is at least CHF 20'000, once every 5 years. "
        "Not counted: the tax on pension money withdrawn and the home's own taxes. The Freedom "
        "figures take the money out of the accounts today and keep the spending as it is."
    )
    if plan.mortgage_rate is None:
        text = "Enter a mortgage rate to see the monthly cost and the net worth. " + text
    found.append(note(text))
    return found


def _menu(ctx: AppContext, view: ProjectView) -> ft.Control:
    project = view.project

    def move(status: str) -> Callable[[Any], None]:
        def change(_: Any) -> None:
            ctx.change(
                lambda r: r.set_project_status(project.id, status),
                f"{project.name}: {STATUS[status].lower()}.",
            )

        return change

    items = [ft.PopupMenuItem(content="Edit", icon=ft.Icons.EDIT, on_click=lambda _: edit())]

    def edit() -> None:
        (home_form if project.kind == HOME else spending_form)(ctx, project)

    icons = {
        DECIDED: ft.Icons.CHECK_CIRCLE_OUTLINE,
        CONSIDERING: ft.Icons.HELP_OUTLINE,
        DROPPED: ft.Icons.CANCEL_OUTLINED,
    }
    for status, icon in icons.items():
        if status != project.status and not (status == DECIDED and project.kind == HOME):
            items.append(
                ft.PopupMenuItem(
                    content=f"Mark as {STATUS[status].lower()}", icon=icon, on_click=move(status)
                )
            )
    items += [
        ft.PopupMenuItem(),
        ft.PopupMenuItem(
            content="Delete the project",
            icon=ft.Icons.DELETE_OUTLINE,
            on_click=lambda _: ctx.confirm(
                f"Delete {project.name}?",
                f"Its {len(view.payments)} payment(s) go too, those already paid included; its "
                "bank lines go back to their usual category. To keep a record, mark it as "
                "dropped instead.",
                lambda: ctx.change(lambda r: r.delete_project(project.id) or True, "Deleted."),
                "Delete",
            ),
        ),
    ]
    return ft.PopupMenuButton(items=items, icon=ft.Icons.MORE_VERT, tooltip="Change the project")


def _status_badge(view: ProjectView) -> ft.Control:
    status = view.project.status
    if status == CONSIDERING:
        return badge(STATUS[status], "Counted nowhere until it is decided")
    colour = OK if status == DECIDED else TEXT_SECONDARY
    text = "Done" if view.done else "Under way" if view.under_way else STATUS[status]
    return ft.Container(
        ft.Text(text, size=11, color=colour),
        border=ft.Border.all(1, colour),
        border_radius=4,
        padding=ft.Padding.symmetric(horizontal=6, vertical=1),
    )


def project_controls(ctx: AppContext, view: ProjectView) -> list[ft.Control]:
    head = ft.Row(
        [
            subheading(view.project.name),
            _status_badge(view),
            ft.Container(expand=True),
            _menu(ctx, view),
        ],
        width=WIDTH,
    )
    body = home_controls(view) if view.project.kind == HOME else spending_controls(ctx, view)
    return [head, *body, ft.Container(height=14)]


# --- The forms -----------------------------------------------------------------------------


def spending_form(ctx: AppContext, project: Project | None = None) -> None:
    name = text_field("Name (a course, a car, a long trip)", project.name if project else "", 412)
    known = project.budget_minor if project else None
    known_id = project.id if project else ""
    budget = text_field("Budget, CHF (optional)", amount_text(known) if known else "", 200)
    day = text_field("First payment (YYYY-MM-DD)", width=200)
    amount = text_field("Amount each time (CHF)", width=200)
    count = text_field("Number of payments", "1", 200)
    every = dropdown("How often", list(EVERY.items()), "1", 200)

    def save() -> bool:
        limit = (
            parse_amount(budget.value or "", allow_negative=False)
            if (budget.value or "").strip()
            else None
        )
        text = name.value or ""
        if project is not None:
            change = ctx.change(
                lambda r: r.update_project(known_id, text, limit) or True, "Project saved."
            )
            return change is not None
        lines: list[Payment] = []
        if (day.value or "").strip() or (amount.value or "").strip():
            lines = instalments(
                parse_date(day.value or ""),
                parse_amount(amount.value or "", allow_negative=False),
                _whole(count, "Number of payments"),
                int(every.value or "1"),
            )

        def write(r: Any) -> str:
            project_id = r.add_project(text, SPENDING, limit)
            r.save_project_payments(project_id, lines)
            return project_id

        return ctx.change(write, f"{text.strip()} added: being considered.") is not None

    fields: list[ft.Control] = [name, budget]
    if project is None:
        fields += [
            ft.Row([day, amount], spacing=12),
            ft.Row([count, every], spacing=12),
            note(
                "The payments can stay empty and be added later, each with its own date and "
                "amount. The project counts nowhere until you mark it as decided."
            ),
        ]
    ctx.form("Edit project" if project else "Add a project", fields, save)


def _percent(field: ft.TextField, name: str, most: float) -> float:
    text = (field.value or "").replace("%", "").replace(",", ".").strip()
    try:
        value = float(text)
    except ValueError:
        value = -1.0
    if not 0 <= value <= most:
        raise ValueError(f"{name}: enter a percentage between 0 and {most:g}.")
    return value / 100


def home_form(ctx: AppContext, project: Project | None = None) -> None:
    plan = project.home if project else None
    known_id = project.id if project else ""
    accounts, rent = ctx.read(lambda r: (own_money_accounts(r), yearly_rent(r)))

    def money(label: str, minor: int | None) -> ft.TextField:
        return text_field(label, amount_text(minor) if minor else "", 200)

    def share(label: str, value: float | None) -> ft.TextField:
        return text_field(label, "" if value is None else f"{value * 100:.4g}", 200)

    start = plan or HomePlan(0, date.today().year + 1, 0, rent_minor=rent)
    name = text_field("Name", project.name if project else "Home", 412)
    price = money("Price, CHF", start.price_minor)
    year = text_field("Year of the purchase", str(start.year), 200)
    income = money("Gross income a year", start.income_minor)
    rent_field = money("Rent replaced, a year", start.rent_minor)
    own = share("Down payment, % of price", start.own_share)
    costs = share("Costs, % of price", start.costs_share)
    rate = share("Mortgage rate, %", start.mortgage_rate)
    growth = share("Price growth a year, %", start.growth)
    test = share("Banks' test rate, %", start.test_rate)
    upkeep = share("Upkeep, % of price", start.upkeep)
    boxes = {i: ft.Checkbox(label=n, value=i in start.accounts) for i, n in accounts}

    def save() -> bool:
        typed = _whole(year, "Year of the purchase")
        if not date.today().year <= typed <= date.today().year + 40:
            raise ValueError("Year of the purchase: enter a year to come.")
        text = (rent_field.value or "").strip()
        new = HomePlan(
            parse_amount(price.value or "", allow_negative=False),
            typed,
            parse_amount(income.value or "", allow_negative=False),
            tuple(i for i, box in boxes.items() if box.value),
            _percent(own, "Down payment", 100),
            _percent(costs, "Purchase costs", 20),
            _percent(rate, "Mortgage rate", 20) if (rate.value or "").strip() else None,
            parse_amount(text, allow_negative=False) if text else 0,
            _percent(growth, "Price growth", 20),
            _percent(test, "Banks' test rate", 20),
            _percent(upkeep, "Upkeep", 20),
            start.limit,
        )
        if not new.price_minor:
            raise ValueError("Enter a price above 0.")
        label = name.value or ""
        if project is not None:
            change = ctx.change(
                lambda r: r.update_project(known_id, label, None, new) or True, "Project saved."
            )
        else:
            change = ctx.change(lambda r: r.add_project(label, HOME, None, new), "Home added.")
        return change is not None

    dialog = ctx.form(
        "Edit home purchase" if project else "Add a home purchase",
        [
            ft.Container(name, padding=ft.Padding.only(top=8)),  # its label, once scrollable
            ft.Row([price, year], spacing=12),
            ft.Row([income, rent_field], spacing=12),
            ft.Row([own, costs], spacing=12),
            ft.Row([rate, growth], spacing=12),
            ft.Row([test, upkeep], spacing=12),
            note("Own money, taken in this order:"),
            *boxes.values(),
        ],
        save,
    )
    if isinstance(dialog.content, ft.Column):
        dialog.content.scroll = ft.ScrollMode.AUTO
        ctx.page.update()


def projects_section(ctx: AppContext) -> list[ft.Control]:
    views, trips, links, names = ctx.read(
        lambda r: (
            project_views(r),
            trips_view(r),
            load_links(r),
            {a.id: a.name for a in r.list_accounts()},
        )
    )
    controls: list[ft.Control] = [
        ft.Row(
            [
                subheading("Projects"),
                ft.Text("The big spending you choose", size=12, color=TEXT_SECONDARY, expand=True),
                other_action("Trips", ft.Icons.FLIGHT_TAKEOFF, lambda _: trips_dialog(ctx)),
                other_action("Home purchase", ft.Icons.HOME, lambda _: home_form(ctx)),
                other_action("Add a project", ft.Icons.ADD, lambda _: spending_form(ctx)),
            ],
            width=WIDTH,
        ),
        note(
            "A decided project's payments are read by the Cash projection, the budget and the "
            "Forecast. One being considered counts nowhere: only its effect is shown here. Trips "
            "are part of Travel in the budget."
        ),
    ]
    for view in views:
        if not view.done:
            controls += project_controls(ctx, view)
    controls += trips_ahead(ctx, trips, names)
    done = [c for view in views if view.done for c in project_controls(ctx, view)]
    done += trips_done(ctx, trips, names, links)
    if done:
        controls += [ft.Container(height=14), subheading("Done"), *done]
    if not views:
        controls.append(
            note(
                "No project yet. A payment already planned in the Cash projection can become one: "
                "its menu, Make it a project."
            )
        )
    return controls
