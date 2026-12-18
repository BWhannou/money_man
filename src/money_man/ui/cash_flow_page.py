"""Cash flow screen: the month's cash flow statement (earned, spent, saved), the fixed costs,
and the categories of the card's discretionary spending."""

from datetime import date
from typing import Any

import flet as ft

from ..data.ledger import CategoryRecord
from ..models.month import Month, month_text
from ..services.cash_flow import cash_flow_months, cash_flow_view
from ..services.flows import month_summary
from .cash_flow_view import TABLE_W, cash_flow_section, pick_payslips, scpi_dialog
from .fixed_costs_view import fixed_costs_section
from .overview import GRID, TEXT_SECONDARY
from .overview_model import format_chf
from .shell import AppContext, dropdown, heading, money_cell, note, text_field
from .table_style import (
    GROUP_BG,
    ROLE_COLORS,
    header_row,
    line_row,
    text_cell,
    title_row,
)
from .transactions_page import setup_categories

TRANSACTIONS_VIEW = "Transactions"


def _months(ctx: AppContext) -> list[str]:
    months = {str(m) for m in ctx.read(cash_flow_months)}
    months.add(month_text(date.today()))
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
    more = [
        ft.PopupMenuItem(
            content="Add SCPI income", icon=ft.Icons.ADD, on_click=lambda _: scpi_dialog(ctx)
        )
    ]
    controls: list[ft.Control] = [
        ft.Row(
            [
                ft.Row(
                    [
                        heading("Cash flow"),
                        picker,
                        ft.TextButton(
                            content="Card transactions",
                            icon=ft.Icons.LIST,
                            on_click=lambda _: open_transactions(ctx, month, False),
                        ),
                    ],
                    spacing=12,
                ),
                ft.Row(
                    [
                        ft.OutlinedButton(
                            content="Import payslips",
                            icon=ft.Icons.RECEIPT_LONG,
                            on_click=lambda _: ctx.page.run_task(pick_payslips, ctx),
                        ),
                        ft.PopupMenuButton(
                            items=more, icon=ft.Icons.MORE_VERT, tooltip="More actions"
                        ),
                    ],
                    spacing=8,
                ),
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            width=TABLE_W,
        ),
    ]
    controls += cash_flow_section(ctx, ctx.read(lambda r: cash_flow_view(r, Month.parse(month))))
    controls.append(ft.Divider(color=GRID, height=32))
    controls += fixed_costs_section(ctx, Month.parse(month))
    controls.append(ft.Divider(color=GRID, height=32))
    controls += categories_section(ctx, month)
    return controls


CAT_NAME_W, CAT_KIND_W, CAT_AMOUNT_W, CAT_BAR_W, CAT_COUNT_W, CAT_EDIT_W = (
    240,
    90,
    130,
    120,
    110,
    40,
)
CAT_W = CAT_NAME_W + CAT_KIND_W + CAT_AMOUNT_W + CAT_BAR_W + CAT_COUNT_W + CAT_EDIT_W + 5 * 8 + 16


def categories_section(ctx: AppContext, month: str) -> list[ft.Control]:
    """The categories the card's transactions are sorted into, with this month's amounts."""
    summary, categories = ctx.read(lambda r: (month_summary(r, month), r.list_categories()))
    actions: list[ft.Control] = []
    if summary.uncategorized:
        actions.append(
            ft.TextButton(
                content=f"Categorize {summary.uncategorized} transaction(s)",
                icon=ft.Icons.LABEL_OUTLINE,
                on_click=lambda _: open_transactions(ctx, month, True),
            )
        )
    if not categories:
        actions.append(
            ft.FilledButton(
                content="Set up the default categories",
                on_click=lambda _: setup_categories(ctx),
            )
        )
    actions.append(
        ft.OutlinedButton(
            content="Add category",
            icon=ft.Icons.ADD,
            on_click=lambda _: category_dialog(ctx, None),
        )
    )
    controls: list[ft.Control] = [
        title_row("Card spending categories", actions, CAT_W),
        ft.Container(
            note(
                "Each card purchase is sorted by its merchant type; change one on the "
                "Transactions screen. The statement above shows the card's spending by category."
            ),
            width=CAT_W,
        ),
    ]
    if not categories:
        return controls
    actual = {line.category_id: line for line in summary.lines if line.category_id}
    spent = sum(
        line.actual_minor for c in categories if c.kind == "expense" and (line := actual.get(c.id))
    )
    controls.append(
        header_row(
            [
                text_cell("Category", CAT_NAME_W, muted=True, size=12),
                text_cell("Kind", CAT_KIND_W, muted=True, size=12),
                text_cell(month, CAT_AMOUNT_W, muted=True, right=True, size=12),
                text_cell("Share of the card", CAT_BAR_W, muted=True, size=12),
                text_cell("Transactions", CAT_COUNT_W, muted=True, size=12),
            ],
            CAT_W,
        )
    )
    for category in categories:
        line = actual.get(category.id)
        amount = line.actual_minor if line else 0
        share = amount / spent if spent and category.kind == "expense" else 0.0
        controls.append(
            line_row(
                [
                    text_cell(category.name, CAT_NAME_W, muted=not amount),
                    text_cell(
                        "Spending" if category.kind == "expense" else "Income",
                        CAT_KIND_W,
                        muted=True,
                        size=12,
                    ),
                    money_cell(
                        format_chf(amount) if amount else "–", CAT_AMOUNT_W, muted=not amount
                    ),
                    ft.Row(
                        [
                            ft.Container(
                                width=max(round(70 * share), 2) if share else 0,
                                height=4,
                                bgcolor=ROLE_COLORS["spending"],
                                border_radius=2,
                            ),
                            ft.Text(f"{share:.0%}" if share else "", size=11, color=TEXT_SECONDARY),
                        ],
                        spacing=6,
                        width=CAT_BAR_W,
                    ),
                    text_cell(
                        f"{line.count} transaction(s)" if line else "",
                        CAT_COUNT_W,
                        muted=True,
                        size=11,
                    ),
                    ft.Container(
                        ft.IconButton(
                            icon=ft.Icons.EDIT_OUTLINED,
                            icon_size=16,
                            icon_color=TEXT_SECONDARY,
                            visual_density=ft.VisualDensity.COMPACT,
                            tooltip="Rename or delete",
                            padding=0,
                            on_click=lambda _, c=category: category_dialog(ctx, c),
                        ),
                        width=CAT_EDIT_W,
                        height=24,
                    ),
                ],
                CAT_W,
            )
        )
    controls.append(
        ft.Container(
            ft.Row(
                [
                    text_cell("Card spending", CAT_NAME_W + CAT_KIND_W + 8, bold=True),
                    money_cell(format_chf(spent), CAT_AMOUNT_W, bold=True),
                ],
                spacing=8,
            ),
            bgcolor=GROUP_BG,
            border_radius=4,
            padding=ft.Padding.symmetric(horizontal=8, vertical=6),
            margin=ft.Margin.only(top=6),
            width=CAT_W,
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
