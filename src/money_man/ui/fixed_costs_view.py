"""Cash flow screen: fixed costs paid outside the credit card (rent, insurance, phone and
internet, subscriptions), income tax under ordinary taxation, and fixed saving (pillar 3a)."""

import flet as ft

from ..engine.fixed_costs import CATEGORIES, KINDS, SAVING, SPENDING, TAX, FixedCost
from ..models.month import Month
from .forms import parse_amount
from .overview import TEXT_SECONDARY
from .overview_model import format_chf
from .shell import AppContext, dropdown, money_cell, note, text_field
from .table_style import group_row, header_row, line_row, text_cell, title_row

FREQUENCY_LABELS = {"monthly": "Monthly", "quarterly": "Quarterly", "yearly": "Yearly"}
NO_TARGET = "none"


def _target_options(ctx: AppContext) -> list[tuple[str, str]]:
    accounts = ctx.read(lambda r: r.list_accounts(include_archived=False))
    return [(NO_TARGET, "Not set (invested by the forecast's allocation)")] + [
        (a.id, a.name) for a in accounts if a.side == "asset"
    ]


NAME_W, AMOUNT_W, OFTEN_W, DAY_W, MONTHS_W, MONTHLY_W, MENU_W = 230, 120, 90, 50, 170, 120, 40
TABLE_W = NAME_W + AMOUNT_W + OFTEN_W + DAY_W + MONTHS_W + MONTHLY_W + MENU_W + 6 * 8 + 16


def _months(cost: FixedCost) -> str:
    return (
        f"{cost.start_month} to {cost.end_month}" if cost.end_month else f"from {cost.start_month}"
    )


def fixed_costs_section(ctx: AppContext, month: Month) -> list[ft.Control]:
    costs = ctx.read(lambda r: r.fixed_costs())
    controls: list[ft.Control] = [
        title_row(
            "Fixed costs",
            [
                ft.OutlinedButton(
                    content="Add fixed cost",
                    icon=ft.Icons.ADD,
                    on_click=lambda _: add_dialog(ctx, month),
                )
            ],
            TABLE_W,
        ),
        ft.Container(
            note(
                "Paid outside the credit card: housing, insurance, telecom, subscriptions, "
                "transport; income tax under ordinary taxation; and fixed saving such as pillar "
                "3a. Each counts in the statement above, by category, in the months it falls due."
            ),
            width=TABLE_W,
        ),
    ]
    if not costs:
        controls.append(note("No fixed cost yet."))
        return controls
    order = {group: i for i, group in enumerate([*CATEGORIES, KINDS[TAX], KINDS[SAVING]])}
    costs.sort(key=lambda c: (order.get(c.group, 99), c.name, c.start_month))
    ended = [c for c in costs if c.end_month and c.end_month < month]
    later = [c for c in costs if c.start_month > month]
    current = [c for c in costs if c not in ended and c not in later]
    controls.append(
        header_row(
            [
                text_cell("Name", NAME_W, muted=True, size=12),
                text_cell("Amount", AMOUNT_W, muted=True, right=True, size=12),
                text_cell("How often", OFTEN_W, muted=True, size=12),
                text_cell("Day", DAY_W, muted=True, size=12),
                text_cell("Months", MONTHS_W, muted=True, size=12),
                text_cell("Per month", MONTHLY_W, muted=True, right=True, size=12),
            ],
            TABLE_W,
        )
    )
    groups: dict[str, list[FixedCost]] = {}
    for cost in current:
        groups.setdefault(cost.group, []).append(cost)
    for group, members in groups.items():
        total = sum(c.monthly_minor for c in members)
        controls.append(
            group_row(
                [
                    text_cell(
                        group, NAME_W + AMOUNT_W + OFTEN_W + DAY_W + MONTHS_W + 32, bold=True
                    ),
                    money_cell(format_chf(total), MONTHLY_W, bold=True),
                ],
                TABLE_W,
            )
        )
        controls += [_row(ctx, cost, month, muted=False) for cost in members]
    if later:
        controls += _fold(
            ctx, later, month, f"Starts later ({len(later)})", f"Costs starting after {month}"
        )
    if ended:
        controls += _fold(
            ctx, ended, month, f"Ended ({len(ended)})", f"Costs that ended before {month}"
        )
    totals = {
        label: sum(c.monthly_minor for c in current if c.kind == kind)
        for kind, label in ((SPENDING, "spending"), (TAX, "income tax"), (SAVING, "saving"))
    }
    shown = [f"{format_chf(v)} of {label}" for label, v in totals.items() if v]
    controls.append(
        ft.Container(
            note("Running now, spread per month: " + " · ".join(shown) + "."),
            padding=ft.Padding.only(left=8, top=6),
        )
    )
    return controls


def _fold(
    ctx: AppContext, costs: list[FixedCost], month: Month, title: str, about: str
) -> list[ft.Control]:
    """Costs not running in ``month`` (ended before it, or starting after it): out of the
    table, under one closed line that opens on a click (to correct one, or look back or
    ahead)."""
    chevron = ft.Icon(ft.Icons.CHEVRON_RIGHT, size=16, color=TEXT_SECONDARY)
    inside = ft.Column(
        [_row(ctx, cost, month, muted=True) for cost in costs], spacing=0, visible=False
    )

    def toggle(_) -> None:
        inside.visible = not inside.visible
        chevron.icon = ft.Icons.EXPAND_MORE if inside.visible else ft.Icons.CHEVRON_RIGHT
        ctx.page.update()

    head = group_row(
        [
            ft.Row(
                [chevron, ft.Text(title, color=TEXT_SECONDARY)],
                spacing=6,
                width=NAME_W + AMOUNT_W + OFTEN_W + DAY_W + MONTHS_W + 32,
            )
        ],
        TABLE_W,
    )
    assert isinstance(head, ft.Container)
    head.on_click = toggle
    head.tooltip = f"{about}: show or hide"
    return [head, inside]


def _row(ctx: AppContext, cost: FixedCost, month: Month, muted: bool) -> ft.Control:
    menu: list[ft.PopupMenuItem] = [
        ft.PopupMenuItem(
            content="New amount",
            icon=ft.Icons.EDIT_OUTLINED,
            on_click=lambda _: change_dialog(ctx, cost, month),
        )
    ]
    if cost.kind == SAVING:
        menu.append(
            ft.PopupMenuItem(
                content="Paid into",
                icon=ft.Icons.ACCOUNT_BALANCE_OUTLINED,
                on_click=lambda _: target_dialog(ctx, cost),
            )
        )
    menu += [
        ft.PopupMenuItem(
            content="First month",
            icon=ft.Icons.EVENT_AVAILABLE,
            on_click=lambda _: start_dialog(ctx, cost),
        ),
        ft.PopupMenuItem(
            content="End", icon=ft.Icons.EVENT_BUSY, on_click=lambda _: end_dialog(ctx, cost, month)
        ),
        ft.PopupMenuItem(),  # a divider before the destructive action
        ft.PopupMenuItem(
            content="Delete (all months)",
            icon=ft.Icons.DELETE_OUTLINE,
            on_click=lambda _: ctx.confirm(
                "Delete fixed cost",
                f"Delete {cost.name} from every month? To stop it from a month on, use "
                "End instead.",
                lambda: ctx.change(lambda r: r.delete_fixed_cost(cost.id), "Deleted."),
                "Delete",
            ),
        ),
    ]
    return line_row(
        [
            text_cell(cost.name, NAME_W - 14, muted=muted),
            money_cell(format_chf(cost.amount_minor), AMOUNT_W, muted=muted),
            text_cell(FREQUENCY_LABELS[cost.frequency], OFTEN_W, muted=True, size=12),
            ft.Container(
                ft.TextButton(
                    content=str(cost.day_of_month),
                    tooltip="Day of the month it is paid: change",
                    on_click=lambda _: day_dialog(ctx, cost),
                    style=ft.ButtonStyle(
                        padding=ft.Padding.symmetric(horizontal=4),
                        visual_density=ft.VisualDensity.COMPACT,
                    ),
                ),
                width=DAY_W,
                height=24,
                alignment=ft.Alignment.CENTER_LEFT,
            ),
            text_cell(_months(cost), MONTHS_W, muted=True, size=12),
            money_cell(format_chf(cost.monthly_minor), MONTHLY_W, muted=muted),
            ft.Container(
                ft.PopupMenuButton(
                    items=menu,
                    icon=ft.Icons.MORE_VERT,
                    icon_size=16,
                    icon_color=TEXT_SECONDARY,
                    tooltip="Change",
                    padding=0,
                ),
                width=MENU_W,
                height=24,
            ),
        ],
        TABLE_W,
        indent=14,
    )


def add_dialog(ctx: AppContext, month: Month) -> None:
    name = text_field("Name (e.g. Rent, Basic health insurance)")
    kind = dropdown("Type", list(KINDS.items()), SPENDING, width=260)
    category = dropdown(
        "Category (spending)", [(c, c) for c in CATEGORIES], CATEGORIES[0], width=260
    )
    amount = text_field("Amount each time (CHF)", width=200)
    frequency = dropdown("How often", list(FREQUENCY_LABELS.items()), "monthly", width=200)
    start = text_field("First month paid (YYYY-MM)", str(month), width=200)
    day = text_field("Day of the month paid (1-31)", "1", width=200)
    end = text_field("Last month (YYYY-MM, blank: still running)", width=320)
    target = dropdown("Paid into (saving)", _target_options(ctx), NO_TARGET, width=380)

    def save() -> bool:
        cents = parse_amount(amount.value or "", allow_negative=False)
        first = Month.parse(start.value or "")
        last = Month.parse(end.value) if (end.value or "").strip() else None
        target_id = None if target.value in (None, NO_TARGET) else target.value
        return (
            ctx.change(
                lambda r: r.add_fixed_cost(
                    name.value or "",
                    kind.value or SPENDING,
                    category.value,
                    cents,
                    frequency.value or "monthly",
                    first,
                    last,
                    _day(day.value),
                    target_id,
                ),
                f"{(name.value or '').strip()} added.",
            )
            is not None
        )

    ctx.form(
        "Add fixed cost",
        [
            name,
            kind,
            category,
            amount,
            frequency,
            start,
            day,
            end,
            target,
            note(
                "Income tax: the instalments or bills of ordinary taxation, shown with the "
                "income. Saving: paid into savings such as pillar 3a, shown as saved. The "
                "category applies to spending only. A yearly cost falls due in its first month "
                "and every 12 months after."
            ),
        ],
        save,
    )


def change_dialog(ctx: AppContext, cost: FixedCost, month: Month) -> None:
    amount = text_field("New amount (CHF)", width=200)
    start = text_field("From month (YYYY-MM)", str(month), width=200)

    def save() -> bool:
        cents = parse_amount(amount.value or "", allow_negative=False)
        since = Month.parse(start.value or "")
        return (
            ctx.change(
                lambda r: r.change_fixed_cost(cost.id, since, cents),
                f"{cost.name}: new amount from {since}.",
            )
            is not None
        )

    ctx.form(
        f"New amount: {cost.name}",
        [
            amount,
            start,
            note(f"Now {format_chf(cost.amount_minor)}. The months before keep the old amount."),
        ],
        save,
    )


def start_dialog(ctx: AppContext, cost: FixedCost) -> None:
    first = text_field("First month paid (YYYY-MM)", str(cost.start_month), width=200)

    def save() -> bool:
        value = Month.parse(first.value or "")
        return (
            ctx.change(
                lambda r: r.set_fixed_cost_start(cost.id, value) or True,
                f"{cost.name} starts in {value}.",
            )
            is not None
        )

    ctx.form(
        f"First month: {cost.name}",
        [
            first,
            note(
                f"Now from {cost.start_month}. The same amount for every month from then on; "
                "to change the amount from a month, use New amount."
            ),
        ],
        save,
    )


def end_dialog(ctx: AppContext, cost: FixedCost, month: Month) -> None:
    last = text_field("Last month paid (YYYY-MM)", str(cost.end_month or month), width=200)

    def save() -> bool:
        until = Month.parse(last.value or "")
        return (
            ctx.change(
                lambda r: r.end_fixed_cost(cost.id, until) or True,
                f"{cost.name} ends after {until}.",
            )
            is not None
        )

    ctx.form(f"End: {cost.name}", [last], save)


def _day(text: str | None) -> int:
    try:
        return int((text or "1").strip())
    except ValueError:
        raise ValueError(f"{text!r} is not a day of the month (1-31).") from None


def day_dialog(ctx: AppContext, cost: FixedCost) -> None:
    day = text_field("Day of the month paid (1-31)", str(cost.day_of_month), width=200)

    def save() -> bool:
        value = _day(day.value)
        return (
            ctx.change(
                lambda r: r.set_fixed_cost_day(cost.id, value) or True,
                f"{cost.name}: paid on day {value}.",
            )
            is not None
        )

    ctx.form(
        f"Day paid: {cost.name}",
        [day, note("Used by the cash projection. Past the month's end: its last day.")],
        save,
    )


def target_dialog(ctx: AppContext, cost: FixedCost) -> None:
    target = dropdown(
        "Paid into", _target_options(ctx), cost.target_account_id or NO_TARGET, width=380
    )

    def save() -> bool:
        value = None if target.value in (None, NO_TARGET) else target.value
        return (
            ctx.change(
                lambda r: r.set_fixed_cost_target(cost.id, value) or True,
                f"{cost.name}: saved.",
            )
            is not None
        )

    ctx.form(
        f"Paid into: {cost.name}",
        [target, note("The forecast moves this saving from the cash account into it.")],
        save,
    )
