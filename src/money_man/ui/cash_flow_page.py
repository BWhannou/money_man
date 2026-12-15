"""Cash flow screen: the month's cash flow statement (earned, spent, saved), the fixed costs,
and the categories of the card's discretionary spending."""

from datetime import date
from typing import Any

import flet as ft

from ..data.ledger import CategoryRecord
from ..services import cash_flow_months, cash_flow_view, month_summary
from .cash_flow_view import cash_flow_section
from .charts import section
from .fixed_costs_view import fixed_costs_section
from .overview import GRID, TEXT_SECONDARY
from .overview_model import format_chf
from .shell import AppContext, dropdown, heading, money_cell, text_field
from .transactions_page import setup_categories

TRANSACTIONS_VIEW = "Transactions"


def _months(ctx: AppContext) -> list[str]:
    months = set(ctx.read(cash_flow_months))
    months.add(date.today().isoformat()[:7])
    return sorted(months, reverse=True)


def cash_flow_page(ctx: AppContext) -> list[ft.Control]:
    months = _months(ctx)
    wanted = ctx.state.extra.get("month")
    month: str = wanted if wanted in months else months[0]

    def select(e: Any) -> None:
        ctx.state.extra["month"] = e.control.value
        ctx.render()

    picker = dropdown("Month", [(m, m) for m in months], month, 140)
    picker.on_select = select
    controls: list[ft.Control] = [
        heading("Cash flow"),
        ft.Row(
            [
                picker,
                ft.TextButton(
                    content="Card transactions of this month",
                    icon=ft.Icons.LIST,
                    on_click=lambda _: open_transactions(ctx, month, False),
                ),
            ],
            spacing=12,
        ),
    ]
    controls += cash_flow_section(ctx, ctx.read(lambda r: cash_flow_view(r, month)))
    controls.append(ft.Divider(color=GRID))
    controls += fixed_costs_section(ctx, month)
    controls.append(ft.Divider(color=GRID))
    controls += categories_section(ctx, month)
    return controls


def categories_section(ctx: AppContext, month: str) -> list[ft.Control]:
    """The categories the card's transactions are sorted into, with this month's amounts."""
    summary, categories = ctx.read(lambda r: (month_summary(r, month), r.list_categories()))
    controls = section(
        "Card spending categories",
        "Each card purchase is sorted by its merchant type (set up the default categories "
        "once); change one on the Transactions screen. The cash flow statement shows the "
        "card's spending by category.",
    )
    controls.append(
        ft.Row(
            [
                ft.OutlinedButton(
                    content="Add category",
                    icon=ft.Icons.ADD,
                    on_click=lambda _: category_dialog(ctx, None),
                ),
                *(
                    [
                        ft.FilledButton(
                            content="Set up the default categories",
                            on_click=lambda _: setup_categories(ctx),
                        )
                    ]
                    if not categories
                    else []
                ),
                *(
                    [
                        ft.TextButton(
                            content=f"Categorize {summary.uncategorized} transaction(s)",
                            icon=ft.Icons.LABEL_OUTLINE,
                            on_click=lambda _: open_transactions(ctx, month, True),
                        )
                    ]
                    if summary.uncategorized
                    else []
                ),
            ],
            spacing=12,
        )
    )
    actual = {line.category_id: line for line in summary.lines if line.category_id}
    for category in categories:
        line = actual.get(category.id)
        controls.append(
            ft.Row(
                [
                    ft.Text(category.name, width=240, size=13),
                    ft.Text(
                        "Spending" if category.kind == "expense" else "Income",
                        width=100,
                        size=13,
                        color=TEXT_SECONDARY,
                    ),
                    money_cell(format_chf(line.actual_minor) if line else "-", 130),
                    ft.Text(
                        f"{line.count} transaction(s)" if line else "",
                        width=150,
                        size=11,
                        color=TEXT_SECONDARY,
                    ),
                    ft.IconButton(
                        icon=ft.Icons.EDIT,
                        tooltip="Rename or delete",
                        on_click=lambda _, c=category: category_dialog(ctx, c),
                    ),
                ],
                spacing=8,
            )
        )
    return controls


def open_transactions(ctx: AppContext, month: str, uncategorized_only: bool) -> None:
    ctx.state.extra["tx_month"] = month
    ctx.state.extra["tx_uncategorized"] = uncategorized_only
    names = [label for label, _, _ in ctx.pages]
    ctx.show(names.index(TRANSACTIONS_VIEW))


def category_dialog(ctx: AppContext, category: CategoryRecord | None) -> None:
    name_field = text_field("Name", category.name if category else "", autofocus=True)
    kind_field = dropdown(
        "Kind",
        [("expense", "Spending"), ("income", "Income")],
        category.kind if category else "expense",
    )

    def save() -> bool:
        name = name_field.value or ""
        kind = kind_field.value or "expense"

        def apply(r) -> bool:
            if category is None:
                r.create_category(name, kind)
            else:
                r.update_category(category.id, name, kind)
            return True

        return ctx.change(apply, f"{name} saved.") is not None

    extra: list[ft.Control] = []
    opened: list[ft.AlertDialog] = []
    if category is not None:

        def delete(_: Any) -> None:
            ctx.close(opened[0])
            ctx.confirm(
                f"Delete the category {category.name}?",
                "Its transactions become uncategorized; its rules are removed.",
                lambda: ctx.change(
                    lambda r: r.delete_category(category.id), f"{category.name} deleted."
                ),
                "Delete",
            )

        extra = [ft.TextButton(content="Delete", icon=ft.Icons.DELETE, on_click=delete)]
    opened.append(
        ctx.form(
            "New category" if category is None else "Category",
            [name_field, kind_field],
            save,
            extra,
        )
    )
