"""Cash flow screen: fixed costs paid outside the credit card (rent, insurance, phone and
internet, subscriptions), income tax under ordinary taxation, and fixed saving (pillar 3a)."""

import flet as ft

from ..engine.fixed_costs import CATEGORIES, KINDS, SAVING, SPENDING, TAX, FixedCost
from .charts import section
from .forms import parse_amount
from .overview import TEXT_SECONDARY
from .overview_model import format_chf
from .shell import AppContext, dropdown, money_cell, note, text_field

FREQUENCY_LABELS = {"monthly": "Monthly", "quarterly": "Quarterly", "yearly": "Yearly"}
NO_TARGET = "none"


def _target_options(ctx: AppContext) -> list[tuple[str, str]]:
    accounts = ctx.read(lambda r: r.list_accounts(include_archived=False))
    return [(NO_TARGET, "Not set (invested by the forecast's allocation)")] + [
        (a.id, a.name) for a in accounts if a.side == "asset"
    ]


def _cell(text: str, width: int, muted: bool = False) -> ft.Control:
    return ft.Text(text, width=width, size=13, color=TEXT_SECONDARY if muted else None)


def _months(cost: FixedCost) -> str:
    return (
        f"{cost.start_month} to {cost.end_month}" if cost.end_month else f"from {cost.start_month}"
    )


def fixed_costs_section(ctx: AppContext, month: str) -> list[ft.Control]:
    costs = ctx.read(lambda r: r.fixed_costs())
    controls = section(
        "Fixed costs",
        "Paid outside the credit card: housing, insurance, telecom, subscriptions, transport; "
        "income tax under ordinary taxation; and fixed saving such as pillar 3a. Each counts "
        "in the cash flow statement, by category, in the months it falls due.",
    )
    controls.append(
        ft.OutlinedButton(
            content="Add fixed cost",
            icon=ft.Icons.ADD,
            on_click=lambda _: add_dialog(ctx, month),
        )
    )
    order = {group: i for i, group in enumerate([*CATEGORIES, KINDS[TAX], KINDS[SAVING]])}
    costs.sort(key=lambda c: (order.get(c.group, 99), c.name, c.start_month))
    current = [c for c in costs if not c.end_month or c.end_month >= month]
    ended = [c for c in costs if c not in current]
    if not costs:
        controls.append(note("No fixed cost yet."))
        return controls
    controls.append(
        ft.Row(
            [
                _cell("Name", 200, True),
                _cell("Category", 160, True),
                money_cell("Amount", 120, muted=True),
                _cell("How often", 90, True),
                _cell("Day", 60, True),
                _cell("Months", 170, True),
                money_cell("Per month", 120, muted=True),
            ],
            spacing=8,
        )
    )
    for cost in current + ended:
        controls.append(_row(ctx, cost, month, muted=cost in ended))
    totals = {
        label: sum(c.monthly_minor for c in current if c.kind == kind)
        for kind, label in ((SPENDING, "spending"), (TAX, "income tax"), (SAVING, "saving"))
    }
    shown = [f"{format_chf(v)} of {label}" for label, v in totals.items() if v]
    controls.append(note("Running now, spread per month: " + ", ".join(shown) + "."))
    return controls


def _row(ctx: AppContext, cost: FixedCost, month: str, muted: bool) -> ft.Control:
    return ft.Row(
        [
            _cell(cost.name, 200, muted),
            _cell(cost.group, 160, muted),
            money_cell(format_chf(cost.amount_minor), 120, muted=muted),
            _cell(FREQUENCY_LABELS[cost.frequency], 90, muted),
            ft.TextButton(
                content=str(cost.day_of_month),
                width=60,
                tooltip="Day of the month it is paid: change",
                on_click=lambda _: day_dialog(ctx, cost),
            ),
            _cell(_months(cost), 170, muted),
            money_cell(format_chf(cost.monthly_minor), 120, muted=muted),
            ft.TextButton(content="New amount", on_click=lambda _: change_dialog(ctx, cost, month)),
            *(
                [
                    ft.TextButton(
                        content="Paid into",
                        tooltip="The account this saving goes to (used by the forecast)",
                        on_click=lambda _: target_dialog(ctx, cost),
                    )
                ]
                if cost.kind == SAVING
                else []
            ),
            ft.TextButton(content="End", on_click=lambda _: end_dialog(ctx, cost, month)),
            ft.IconButton(
                icon=ft.Icons.DELETE_OUTLINE,
                tooltip="Delete (all months)",
                on_click=lambda _: ctx.confirm(
                    "Delete fixed cost",
                    f"Delete {cost.name} from every month? To stop it from a month on, use "
                    "End instead.",
                    lambda: ctx.change(lambda r: r.delete_fixed_cost(cost.id), "Deleted."),
                    "Delete",
                ),
            ),
        ],
        spacing=8,
    )


def add_dialog(ctx: AppContext, month: str) -> None:
    name = text_field("Name (e.g. Rent, Basic health insurance)")
    kind = dropdown("Type", list(KINDS.items()), SPENDING, width=260)
    category = dropdown(
        "Category (spending)", [(c, c) for c in CATEGORIES], CATEGORIES[0], width=260
    )
    amount = text_field("Amount each time (CHF)", width=200)
    frequency = dropdown("How often", list(FREQUENCY_LABELS.items()), "monthly", width=200)
    start = text_field("First month paid (YYYY-MM)", month, width=200)
    day = text_field("Day of the month paid (1-31)", "1", width=200)
    end = text_field("Last month (YYYY-MM, blank: still running)", width=320)
    target = dropdown("Paid into (saving)", _target_options(ctx), NO_TARGET, width=380)

    def save() -> bool:
        cents = parse_amount(amount.value or "", allow_negative=False)
        target_id = None if target.value in (None, NO_TARGET) else target.value
        return (
            ctx.change(
                lambda r: r.add_fixed_cost(
                    name.value or "",
                    kind.value or SPENDING,
                    category.value,
                    cents,
                    frequency.value or "monthly",
                    (start.value or "").strip(),
                    (end.value or "").strip() or None,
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


def change_dialog(ctx: AppContext, cost: FixedCost, month: str) -> None:
    amount = text_field("New amount (CHF)", width=200)
    start = text_field("From month (YYYY-MM)", month, width=200)

    def save() -> bool:
        cents = parse_amount(amount.value or "", allow_negative=False)
        return (
            ctx.change(
                lambda r: r.change_fixed_cost(cost.id, (start.value or "").strip(), cents),
                f"{cost.name}: new amount from {(start.value or '').strip()}.",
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


def end_dialog(ctx: AppContext, cost: FixedCost, month: str) -> None:
    last = text_field("Last month paid (YYYY-MM)", cost.end_month or month, width=200)

    def save() -> bool:
        return (
            ctx.change(
                lambda r: r.end_fixed_cost(cost.id, (last.value or "").strip()) or True,
                f"{cost.name} ends after {(last.value or '').strip()}.",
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
