"""The Finance screen's Budget section (Phase 5d slice 3, docs/finance.md): the year's
amounts while no month is complete, then what is spent against them."""

import calendar
from typing import Any

import flet as ft

from ..data.repository import Repository
from ..engine.budget_plan import ADJUSTABLE, FIXED, ONE_OFF, BudgetLine
from ..services.budget import (
    BudgetView,
    budget_view,
    budget_years,
    save_amounts,
    total,
    typed_amounts,
)
from .forms import parse_amount
from .freedom_view import WIDTH, chf, francs, signed
from .overview import tile
from .shell import AppContext, dropdown, note, other_action, subheading, text_field
from .table_style import group_row, header_row, line_row, text_cell, warning
from .theme import FALL, OK, TEXT_SECONDARY

GROUPS = (
    (FIXED, "Fixed", "from the fixed costs and the loan"),
    (ADJUSTABLE, "Adjustable", "the cards and Revolut"),
    (ONE_OFF, "One-off", "from the planned payments"),
)
YEAR_KEY = "budget_year"
PLAN_COLUMNS = (256, 110, 110, 100, 208)
TRACK_COLUMNS = (214, 78, 78, 78, 78, 78, 78, 78)


def month_name(number: int) -> str:
    return calendar.month_name[number]


def origin(view: BudgetView, line: BudgetLine) -> str:
    if line.kind == FIXED:
        return "fixed costs" if line.key != "loan" else "loan schedule"
    if line.kind == ONE_OFF:
        return "planned payments"
    if line.typed:
        return "typed"
    return f"last 12 months {view.inflation * 100:+.1f} %"


def tiles(view: BudgetView) -> ft.Control:
    everything = total(list(view.lines))
    months = view.months_known
    first = tile(
        f"Budget {view.year}",
        chf(everything.budget_minor),
        f"{francs(round(everything.budget_minor / 12))} a month on average",
        width=250,
    )
    if months:
        over = everything.over_minor
        change = everything.landing_minor - everything.budget_minor
        boxes = [
            first,
            tile(
                f"Spent to end {month_name(months)}",
                chf(everything.spent_minor),
                f"{francs(abs(over))} {'over' if over > 0 else 'under'} the budget to date",
                width=250,
                border=FALL if over > 0 else OK,
            ),
            tile(
                f"Landing {view.year}",
                chf(everything.landing_minor),
                f"{signed(change)} against the budget",
                width=250,
            ),
        ]
    else:
        adjustable = total(view.of(ADJUSTABLE)).budget_minor
        boxes = [
            first,
            tile(
                "Of it adjustable",
                chf(adjustable),
                "the cards and Revolut",
                width=250,
            ),
        ]
        if view.leaves:
            boxes.append(
                tile(
                    "Left to save and invest",
                    chf(view.leaves.left_minor),
                    "expected income less the budget",
                    width=250,
                )
            )
    return ft.Row(boxes, spacing=12, wrap=True)


def _a_month(line: BudgetLine, width: int, bold: bool) -> ft.Control:
    """What can be spent in each month left; for the travels, what no trip has taken yet."""
    if line.by_trip:
        color = FALL if line.free_minor < 0 else None
        text = f"free {francs(line.free_minor)}" if line.months_known < 12 else "–"
        return text_cell(text, width, right=True, bold=bold, color=color)
    left = line.left_a_month_minor
    return text_cell("–" if left is None else francs(left), width, right=True, bold=bold)


def _cells(
    view: BudgetView,
    line: BudgetLine,
    columns: tuple[int, ...],
    bold: bool = False,
    everyday: BudgetLine | None = None,
) -> list[ft.Control]:
    """``everyday``: what the monthly amount of a group is read from, when not from it all."""

    def money(value: int | None, width: int, color: str | None = None) -> ft.Control:
        text = "–" if value is None else francs(value)
        return text_cell(text, width, right=True, bold=bold, color=color)

    if not view.months_known:
        return [
            money(line.base_minor, columns[1]),
            money(line.budget_minor, columns[2]),
            _a_month(everyday, columns[3], bold)
            if everyday
            else _a_month(line, columns[3], bold)
            if line.by_trip
            else money(round(line.budget_minor / 12), columns[3]),
        ]
    over = line.over_minor
    colour = FALL if line.is_over else None
    monthly = everyday or (line if line.kind == ADJUSTABLE else None)
    return [
        money(line.budget_minor, columns[1]),
        text_cell("by trip", columns[2], right=True, muted=True)
        if line.by_trip
        else money(line.to_date_minor, columns[2]),
        money(line.spent_minor, columns[3]),
        text_cell(signed(over) if over else "0", columns[4], right=True, bold=bold, color=colour),
        money(line.left_minor, columns[5]),
        _a_month(monthly, columns[6], bold) if monthly else money(None, columns[6]),
        money(line.landing_minor, columns[7]),
    ]


def table(view: BudgetView) -> list[ft.Control]:
    if view.months_known:
        columns = TRACK_COLUMNS
        titles = (
            "",
            "Budget",
            "To date",
            "Spent",
            "Over / under",
            "Left",
            "Left a month",
            "Landing",
        )
    else:
        columns = PLAN_COLUMNS
        titles = ("", "Last 12 months", f"Budget {view.year}", "A month", "Origin")
    rows: list[ft.Control] = [
        header_row(
            [
                text_cell(t, w, muted=True, size=12, right=0 < i and t != "Origin")
                for i, (t, w) in enumerate(zip(titles, columns, strict=True))
            ],
            WIDTH,
        )
    ]
    for kind, title, words in GROUPS:
        lines = view.of(kind)
        if not lines:
            continue
        head = ft.Row(
            [
                ft.Text(title, weight=ft.FontWeight.W_600),
                *([] if view.months_known else [note(words)]),
            ],
            spacing=6,
            width=columns[0],
        )
        everyday = view.everyday if kind == ADJUSTABLE else None
        cells = _cells(view, total(lines), columns, bold=True, everyday=everyday)
        rows.append(group_row([head, *cells], WIDTH))
        for line in lines:
            cells = [text_cell(line.name, columns[0] - 14), *_cells(view, line, columns)]
            if not view.months_known:
                cells.append(text_cell(origin(view, line), columns[4], muted=True, size=12))
            rows.append(line_row(cells, WIDTH, indent=14))
    everything = total(list(view.lines))
    rows.append(
        line_row(
            [
                text_cell("Total spending", columns[0], bold=True),
                *_cells(view, everything, columns, bold=True),
            ],
            WIDTH,
            subtotal=True,
        )
    )
    return rows


def leaves_text(view: BudgetView) -> str | None:
    found = view.leaves
    if found is None:
        return None
    if view.months_known == 12:
        text = (
            f"What {view.year} left: {francs(found.income_minor)} after tax (with the employer's "
            f"money) - {francs(found.spending_minor)} spent = {francs(found.left_minor)} to save "
            "and invest."
        )
        if found.goal_minor is None or found.markets_minor is None:
            return text
        return (
            f"{text} The net worth goal was {francs(found.goal_minor)}: the markets had to bring "
            f"{francs(found.markets_minor)}."
        )
    spending = "landing" if view.months_known else "budget"
    text = (
        f"What this budget leaves: {francs(found.income_minor)} expected after tax (with the "
        f"employer's money) - {francs(found.spending_minor)} {spending} = "
        f"{francs(found.left_minor)} to save and invest."
    )
    if found.goal_minor is None or found.markets_minor is None:
        return text
    text += f" The net worth goal of {view.year} is {francs(found.goal_minor)}: "
    if found.markets_minor:
        return text + f"{francs(found.markets_minor)} would have to come from the markets."
    return text + "it is reached without any return from the markets."


def notes(view: BudgetView) -> list[ft.Control]:
    lines = []
    if view.months_known:
        lines.append(
            f"To date: January to {month_name(view.months_known)}. Fixed and one-off amounts "
            "count in the month they are due, the adjustable ones are spread evenly. Landing: "
            "what is spent, plus the budget of the remaining months."
        )
    else:
        lines.append("No month to compare yet: a month counts once its card statements are in.")
    if any(x.by_trip for x in view.lines) and view.months_known < 12:
        column = "Left a month" if view.months_known else "A month"
        lines.append(
            f"{column}: what each month left can take, updated at every import. Travel goes by "
            "trip: free is what is left after the budgets of the trips planned, and it is not "
            "in the monthly amount of the adjustable spending."
        )
    lines.append(
        f"Last 12 months: {view.base_first} to {view.base_last}, raised by the Forecast's "
        "inflation. Taxes, saving and investing are not in the budget."
    )
    return [note(text) for text in lines]


def _amount_fields(repository: Repository) -> list[tuple[str, str]]:
    return [(c.id, c.name) for c in repository.list_categories() if c.kind == "expense"]


def amounts_form(ctx: AppContext, view: BudgetView) -> None:
    choices = ctx.read(_amount_fields)
    typed = ctx.read(lambda r: typed_amounts(r, view.year))
    shown = {line.key: line for line in view.of(ADJUSTABLE)}
    fields: dict[str, ft.TextField] = {}
    for key, name in choices:
        line = shown.get(key)
        fields[key] = text_field(
            f"{name} (now {francs(line.budget_minor if line else 0)})",
            f"{typed[key] / 100:.2f}" if key in typed else "",
            width=400,
        )

    def save() -> bool:
        amounts = {}
        for key, name in choices:
            text = (fields[key].value or "").strip()
            if text:
                try:
                    amounts[key] = parse_amount(text, allow_negative=False)
                except ValueError as error:
                    raise ValueError(f"{name}: {error}") from None
        ctx.change(lambda r: save_amounts(r, view.year, amounts), f"Budget {view.year} saved.")
        return True

    ctx.form(
        f"Adjustable amounts {view.year}",
        [
            note(
                "CHF for the whole year. Empty: the last 12 months raised by the inflation. "
                "Fixed costs and planned payments are changed on their own screens."
            ),
            *fields.values(),
        ],
        save,
    )


def budget_section(ctx: AppContext) -> list[ft.Control]:
    years = ctx.read(lambda r: budget_years(r))
    chosen = ctx.state.extra.get(YEAR_KEY)
    year = chosen if chosen in years else years[-1]
    view = ctx.read(lambda r: budget_view(r, year=year))
    head: list[ft.Control] = [
        subheading(f"Budget {year}"),
        ft.Text("The year's spending, by category", size=12, color=TEXT_SECONDARY, expand=True),
    ]
    if len(years) > 1:

        def choose(e: Any) -> None:
            ctx.state.extra[YEAR_KEY] = int(e.control.value)
            ctx.render()

        picker = dropdown("Year", [(str(y), str(y)) for y in years], str(year), 120)
        picker.on_select = choose
        head.append(picker)
    if view is None:
        return [
            ft.Row(head, width=WIDTH),
            note("It starts from last year's spending: import the card statements first."),
        ]

    def edit(_: Any) -> None:
        amounts_form(ctx, view)

    head.append(other_action("Edit amounts", ft.Icons.EDIT_OUTLINED, edit))
    controls: list[ft.Control] = [ft.Row(head, width=WIDTH), tiles(view), *table(view)]
    leaves = leaves_text(view)
    if leaves:
        controls.append(
            ft.Container(
                ft.Text(leaves, size=13), width=WIDTH, padding=ft.Padding.only(top=8, bottom=4)
            )
        )
    if view.waiting:
        controls.append(ft.Container(warning(f"{view.waiting}."), width=WIDTH))
    return [*controls, *notes(view)]
