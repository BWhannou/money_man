"""Budget screen: one month's income, spending, saving rate, and budget versus actual."""

from datetime import date
from typing import Any

import flet as ft

from ..data.ledger import CategoryRecord
from ..engine.budget import CategoryLine, MonthSummary
from ..services import cash_flow_months, cash_flow_view, month_summary
from .cash_flow_view import cash_flow_section
from .fixed_costs_view import fixed_costs_section
from .forms import parse_amount
from .overview import GRID, SERIES, TEXT_SECONDARY, tile
from .overview_model import format_chf
from .shell import AppContext, dropdown, heading, money_cell, note, subheading, text_field

OVER = "#b3261e"
TRANSACTIONS_VIEW = "Transactions"


def _percent(rate) -> str:
    return "-" if rate is None else f"{rate * 100:.0f} %"


def _months(ctx: AppContext) -> list[str]:
    months = set(ctx.read(cash_flow_months))
    months.add(date.today().isoformat()[:7])
    return sorted(months, reverse=True)


def budget_page(ctx: AppContext) -> list[ft.Control]:
    months = _months(ctx)
    wanted = ctx.state.extra.get("month")
    month: str = wanted if wanted in months else months[0]
    summary, categories, accounts = ctx.read(
        lambda r: (month_summary(r, month), r.list_categories(), r.list_accounts())
    )
    card_accounts = {a.id for a in accounts if a.account_type == "credit_card"}
    repayments = ctx.read(
        lambda r: [
            t
            for t in r.list_transactions(month=month)
            if t.account_id in card_accounts
            and t.direction == "inflow"
            and not t.transfer_id
            and not t.excluded
            and t.category_kind is None
        ]
    )

    def select(e: Any) -> None:
        ctx.state.extra["month"] = e.control.value
        ctx.render()

    picker = dropdown("Month", [(m, m) for m in months], month, 140)
    picker.on_select = select
    controls: list[ft.Control] = [
        heading("Budget"),
        ft.Row(
            [
                picker,
                ft.OutlinedButton(
                    content="Add category",
                    icon=ft.Icons.ADD,
                    on_click=lambda _: category_dialog(ctx, None, month),
                ),
                ft.TextButton(
                    content="Transactions of this month",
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
    controls.append(subheading("Budget versus actual (statements)"))
    controls.append(_tiles(summary))

    if summary.uncategorized:
        controls.append(
            _hint(
                f"{summary.uncategorized} transaction(s) without a category: they count as "
                "income or spending by direction.",
                "Categorize",
                lambda _: open_transactions(ctx, month, True),
            )
        )
    if repayments:
        total = sum(t.amount_minor for t in repayments)
        controls.append(
            _hint(
                f"{len(repayments)} payment(s) into a credit card ({format_chf(total)}) count "
                "as income. A card repayment is a transfer from your current account: mark "
                "it as one.",
                "Review",
                lambda _: open_transactions(ctx, month, True),
            )
        )
    if summary.transaction_count == 0:
        controls.append(
            note(
                "No transactions this month. Import a statement on the Transactions screen. "
                "Budgets can be set anyway."
            )
        )

    lines = {line.category_id: line for line in summary.lines if line.category_id}
    by_kind: dict[str, list[CategoryRecord]] = {"income": [], "expense": []}
    for category in categories:
        by_kind[category.kind].append(category)
    for kind, title in (("income", "Income"), ("expense", "Spending")):
        controls.append(ft.Divider(color=GRID))
        actual = summary.income_minor if kind == "income" else summary.expense_minor
        planned = summary.budget_income_minor if kind == "income" else summary.budget_expense_minor
        controls.append(
            ft.Row(
                [
                    subheading(title),
                    money_cell(f"{format_chf(actual)} of {format_chf(planned)}", 300, bold=True),
                ],
                width=820,
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            )
        )
        controls.append(_header())
        for category in by_kind[kind]:
            line = lines.get(category.id) or CategoryLine(
                category.id, category.name, kind, None, 0, 0
            )
            controls.append(_line(ctx, category, line, month))
        for line in summary.lines:
            if line.category_id is None and line.kind == kind:
                controls.append(_line(ctx, None, line, month))
    controls.append(
        note(
            "Budgets apply from the month they are set until changed. Transfers between your "
            f"own accounts ({format_chf(summary.transfer_net_minor, signed=True)} this month) "
            "and excluded rows such as currency exchanges "
            f"({format_chf(summary.excluded_net_minor, signed=True)}) are not income or "
            "spending."
        )
    )
    return controls


def _tiles(summary: MonthSummary) -> ft.Control:
    return ft.Row(
        [
            tile("Income", format_chf(summary.income_minor), _vs(summary.budget_income_minor)),
            tile("Spending", format_chf(summary.expense_minor), _vs(summary.budget_expense_minor)),
            tile(
                "Saved",
                format_chf(summary.saving_minor, signed=True),
                f"saving rate {_percent(summary.saving_rate)}",
            ),
            tile(
                "Invested",
                format_chf(summary.invested_minor),
                f"investment rate {_percent(summary.investment_rate)}",
            ),
        ],
        spacing=12,
        wrap=True,
    )


def _vs(budget_minor: int) -> str:
    return f"budget {format_chf(budget_minor)}" if budget_minor else "no budget"


def _hint(text: str, action: str, on_click) -> ft.Control:
    return ft.Row(
        [
            ft.Icon(ft.Icons.INFO_OUTLINE, size=18, color=TEXT_SECONDARY),
            ft.Text(text, size=13, width=640),
            ft.TextButton(content=action, on_click=on_click),
        ],
        spacing=8,
    )


def _header() -> ft.Control:
    return ft.Row(
        [
            ft.Text("Category", width=240, weight=ft.FontWeight.W_600),
            money_cell("Budget", 130, bold=True),
            money_cell("Actual", 130, bold=True),
            ft.Container(width=180),
            ft.Text("", width=150),
        ]
    )


def _line(
    ctx: AppContext, category: CategoryRecord | None, line: CategoryLine, month: str
) -> ft.Control:
    budget = line.budget_minor
    over = budget is not None and line.actual_minor > budget and line.kind == "expense"
    if budget:
        bar: ft.Control = ft.ProgressBar(
            value=max(0.0, min(line.actual_minor / budget, 1.0)),
            color=OVER if over else SERIES,
            bgcolor=GRID,
            width=180,
            bar_height=6,
            border_radius=3,
        )
    else:
        bar = ft.Container(width=180)
    if over:
        status = ft.Row(
            [
                ft.Icon(ft.Icons.WARNING_AMBER, size=14, color=OVER),
                ft.Text(f"over by {format_chf(line.actual_minor - (budget or 0))}", size=11),
            ],
            spacing=4,
            width=150,
        )
    elif budget:
        remaining = line.remaining_minor or 0
        label = "left" if line.kind == "expense" else "to come"
        status = ft.Text(
            f"{format_chf(max(remaining, 0))} {label}", size=11, color=TEXT_SECONDARY, width=150
        )
    else:
        status = ft.Text(
            f"{line.count} transaction(s)" if line.count else "",
            size=11,
            color=TEXT_SECONDARY,
            width=150,
        )
    edit: ft.Control = (
        ft.IconButton(
            icon=ft.Icons.EDIT,
            tooltip="Budget and category settings",
            on_click=lambda _: category_dialog(ctx, category, month, line.budget_minor),
        )
        if category
        else ft.Container(width=40)
    )
    return ft.Row(
        [
            ft.Text(f"   {line.name}", width=240, size=13, italic=category is None),
            money_cell(format_chf(budget) if budget is not None else "-", 130, muted=True),
            money_cell(format_chf(line.actual_minor), 130),
            bar,
            status,
            edit,
        ],
        spacing=8,
    )


def open_transactions(ctx: AppContext, month: str, uncategorized_only: bool) -> None:
    ctx.state.extra["tx_month"] = month
    ctx.state.extra["tx_uncategorized"] = uncategorized_only
    names = [label for label, _, _ in ctx.pages]
    ctx.show(names.index(TRANSACTIONS_VIEW))


def category_dialog(
    ctx: AppContext, category: CategoryRecord | None, month: str, budget: int | None = None
) -> None:
    name_field = text_field("Name", category.name if category else "", autofocus=True)
    kind_field = dropdown(
        "Kind",
        [("expense", "Spending"), ("income", "Income")],
        category.kind if category else "expense",
    )
    budget_field = text_field(
        f"Monthly budget from {month} (CHF)",
        f"{budget / 100:.2f}" if budget is not None else "",
        helper="Empty or 0: no budget from this month on",
    )

    def save() -> bool:
        name = name_field.value or ""
        kind = kind_field.value or "expense"
        text = (budget_field.value or "").strip()
        amount = parse_amount(text, allow_negative=False) if text else None

        def apply(r) -> bool:
            category_id = r.create_category(name, kind) if category is None else category.id
            if category is not None:
                r.update_category(category_id, name, kind)
            value = 0 if amount is None and budget is not None else amount
            if value is not None:
                r.set_budget(category_id, month, value)
            return True

        return ctx.change(apply, f"{name} saved.") is not None

    extra: list[ft.Control] = []
    opened: list[ft.AlertDialog] = []
    if category is not None:

        def delete(_: Any) -> None:
            ctx.close(opened[0])
            ctx.confirm(
                f"Delete the category {category.name}?",
                "Its transactions become uncategorized; its budgets and rules are removed.",
                lambda: ctx.change(
                    lambda r: r.delete_category(category.id), f"{category.name} deleted."
                ),
                "Delete",
            )

        extra = [ft.TextButton(content="Delete", icon=ft.Icons.DELETE, on_click=delete)]
    opened.append(
        ctx.form(
            "New category" if category is None else "Category",
            [name_field, kind_field, budget_field],
            save,
            extra,
        )
    )
