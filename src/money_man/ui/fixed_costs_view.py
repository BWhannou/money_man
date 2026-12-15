"""Budget screen: fixed costs paid outside the credit card (rent, phone and internet,
subscriptions) and income tax under ordinary taxation."""

import flet as ft

from ..engine.fixed_costs import KINDS, SPENDING, FixedCost
from .charts import section
from .forms import parse_amount
from .overview import TEXT_SECONDARY
from .overview_model import format_chf
from .shell import AppContext, dropdown, money_cell, note, text_field

FREQUENCY_LABELS = {"monthly": "Monthly", "quarterly": "Quarterly", "yearly": "Yearly"}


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
        "Paid outside the credit card: rent, phone and internet, subscriptions, and income "
        "tax under ordinary taxation. Each counts in the cash flow statement in the months "
        "it falls due.",
    )
    controls.append(
        ft.OutlinedButton(
            content="Add fixed cost",
            icon=ft.Icons.ADD,
            on_click=lambda _: add_dialog(ctx, month),
        )
    )
    current = [c for c in costs if not c.end_month or c.end_month >= month]
    ended = [c for c in costs if c not in current]
    if not costs:
        controls.append(note("No fixed cost yet."))
        return controls
    controls.append(
        ft.Row(
            [
                _cell("Name", 200, True),
                _cell("Type", 100, True),
                money_cell("Amount", 120, muted=True),
                _cell("How often", 90, True),
                _cell("Months", 170, True),
                money_cell("Per month", 120, muted=True),
            ],
            spacing=8,
        )
    )
    for cost in current + ended:
        controls.append(_row(ctx, cost, month, muted=cost in ended))
    per_month = sum(c.monthly_minor for c in current if c.kind == SPENDING)
    tax = sum(c.monthly_minor for c in current if c.kind != SPENDING)
    controls.append(
        note(
            f"Running now, spread per month: {format_chf(per_month)} of spending"
            + (f" and {format_chf(tax)} of income tax." if tax else ".")
        )
    )
    return controls


def _row(ctx: AppContext, cost: FixedCost, month: str, muted: bool) -> ft.Control:
    return ft.Row(
        [
            _cell(cost.name, 200, muted),
            _cell(KINDS[cost.kind], 100, muted),
            money_cell(format_chf(cost.amount_minor), 120, muted=muted),
            _cell(FREQUENCY_LABELS[cost.frequency], 90, muted),
            _cell(_months(cost), 170, muted),
            money_cell(format_chf(cost.monthly_minor), 120, muted=muted),
            ft.TextButton(content="New amount", on_click=lambda _: change_dialog(ctx, cost, month)),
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
    name = text_field("Name (e.g. Rent, Phone and internet)")
    kind = dropdown("Type", list(KINDS.items()), SPENDING, width=200)
    amount = text_field("Amount each time (CHF)", width=200)
    frequency = dropdown("How often", list(FREQUENCY_LABELS.items()), "monthly", width=200)
    start = text_field("First month paid (YYYY-MM)", month, width=200)
    end = text_field("Last month (YYYY-MM, blank: still running)", width=320)

    def save() -> bool:
        cents = parse_amount(amount.value or "", allow_negative=False)
        return (
            ctx.change(
                lambda r: r.add_fixed_cost(
                    name.value or "",
                    kind.value or SPENDING,
                    cents,
                    frequency.value or "monthly",
                    (start.value or "").strip(),
                    (end.value or "").strip() or None,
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
            amount,
            frequency,
            start,
            end,
            note(
                "Income tax: the instalments or bills of ordinary taxation. It is shown with "
                "the income, as tax, not as spending. A yearly cost falls due in its first "
                "month and every 12 months after."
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
                lambda r: r.end_fixed_cost(cost.id, (last.value or "").strip()),
                f"{cost.name} ends after {(last.value or '').strip()}.",
            )
            is not None
        )

    ctx.form(f"End: {cost.name}", [last], save)
