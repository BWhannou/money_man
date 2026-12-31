"""The Finance screen's Financial Freedom section (Phase 5d slice 2, docs/finance.md)."""

from dataclasses import replace
from datetime import date
from typing import Any

import flet as ft

from ..data.repository import Repository
from ..engine.freedom import FreedomResult, paces, years_between
from ..services.freedom import (
    FreedomView,
    freedom_view,
    load_settings,
    save_settings,
)
from ..services.freedom_budget import BudgetFreedom, budget_freedom
from .charts import line_chart
from .forms import parse_amount, parse_date
from .freedom_stress_view import stress_test
from .overview import SERIES, tile
from .shell import AppContext, note, other_action, subheading, text_field
from .table_style import header_row, line_row, text_cell
from .theme import FALL, OK, PUMPKIN, RISE, TEXT_SECONDARY

NEEDED = "#8c8c8c"
COLUMNS = (96, 80, 104, 110, 110, 96, 90, 90)
WIDTH = sum(COLUMNS) + 8 * 7 + 16


def francs(minor: int) -> str:
    return f"{round(minor / 100):,}".replace(",", "'")


def chf(minor: int) -> str:
    return f"CHF {francs(minor)}"


def signed(minor: int) -> str:
    return ("+" if minor >= 0 else "-") + francs(abs(minor))


def reached_text(result: FreedomResult) -> str:
    if result.reached is None:
        return "not by 65"
    if result.reached == result.path[0].day:
        return "already"
    if result.reached >= result.inputs.retirement:
        return "only at 65"
    return f"end {result.reached.year}"


def when_text(result: FreedomResult) -> str:
    """How far from the target it is reached."""
    target = result.inputs.target
    if result.reached is None:
        return "not before 65"
    years = target.year - result.reached.year
    if years == 0:
        return f"on time (end {target.year})"
    side = "before" if years > 0 else "after"
    return f"{abs(years)} year{'s' if abs(years) != 1 else ''} {side} the target"


def tiles(view: FreedomView, budget: BudgetFreedom | None) -> ft.Control:
    base = view.baseline
    today = base.today
    by_group: dict[str, int] = {}
    for _, group, value, _, _ in view.holdings:
        by_group[group] = by_group.get(group, 0) + value
    first, *others = [f"{g.split()[0]} {francs(v)}" for g, v in by_group.items()] or [""]
    ahead = today.projected_minor - today.needed_minor
    width = 203 if budget else 250
    boxes = [
        tile(
            "Counted accounts today", chf(today.projected_minor), first, " · ".join(others), width
        ),
        tile(
            "Needed today (Baseline)",
            chf(today.needed_minor),
            f"{'ahead' if ahead >= 0 else 'short'} by {francs(abs(ahead))} today",
            more="",
            width=width,
            border=OK if ahead >= 0 else FALL,
        ),
        tile("Reached at today's pace", reached_text(base), when_text(base), "", width, PUMPKIN),
    ]
    if budget:
        boxes.append(
            tile(
                f"With the {budget.year} budget",
                reached_text(budget.result),
                when_text(budget.result),
                "",
                width,
                SERIES,
            )
        )
    return ft.Row(boxes, spacing=12, wrap=True)


def path_chart(
    result: FreedomResult, name: str = "At today's pace", colour: str = PUMPKIN
) -> ft.Control:
    """x: the year ends are whole numbers (this year's end is 0), today a little before."""
    today = result.inputs.today
    points = [p for p in result.path if p.day <= result.inputs.target]

    def x(day: date) -> float:
        year_end = date(day.year, 12, 31)
        return round(day.year - today.year - years_between(day, year_end), 3)

    def series(values: list[tuple[date, int]]) -> list[tuple[float, float, str]]:
        return [(x(day), v / 100, f"{day:%d.%m.%Y}: {chf(v)}") for day, v in values]

    projected = series([(p.day, p.projected_minor) for p in points])
    needed = series([(p.day, p.needed_minor) for p in points])
    labels = {x(p.day): str(p.day.year) for p in points[1:]}
    if x(today) < -0.4:  # far enough from this year's end to have its own label
        labels[x(today)] = "today"
    reached = {x(p.day): OK for p in points if result.reached and p.day == result.reached}
    return ft.Column(
        [
            ft.Container(
                line_chart(
                    [
                        (name, projected, colour, False),
                        ("Needed", needed, NEEDED, True),
                    ],
                    labels,
                    height=220,
                    markers=reached,
                    show_ends=True,
                ),
                padding=ft.Padding.only(right=20),
            ),
            ft.Row(
                [
                    ft.Container(width=14, height=3, bgcolor=colour),
                    ft.Text(name[0].lower() + name[1:], size=11, color=TEXT_SECONDARY),
                    ft.Container(width=14, height=3, bgcolor=NEEDED),
                    ft.Text("needed that day to coast (Baseline)", size=11, color=TEXT_SECONDARY),
                ],
                spacing=6,
            ),
        ],
        width=WIDTH,
        spacing=4,
    )


def charts(ctx: AppContext, view: FreedomView, budget: BudgetFreedom | None) -> list[ft.Control]:
    """One chart at a time: the amount needed depends on how the accounts are filled, so
    each path has its own."""
    pace = path_chart(view.baseline)
    if budget is None:
        return [pace]
    with_budget = path_chart(budget.result, f"With the {budget.year} budget", SERIES)
    with_budget.visible = False

    def switch(e: Any) -> None:
        chosen = "budget" in e.control.selected
        pace.visible, with_budget.visible = not chosen, chosen
        ctx.page.update()

    buttons = ft.SegmentedButton(
        selected=["pace"],
        segments=[
            ft.Segment(value="pace", label="Today's pace"),
            ft.Segment(value="budget", label=f"{budget.year} budget"),
        ],
        on_change=switch,
        show_selected_icon=False,
    )
    return [buttons, pace, with_budget]


def budget_table(view: FreedomView, budget: BudgetFreedom) -> list[ft.Control]:
    """Today's pace and the budget side by side, in the Baseline."""
    now, then = view.baseline, budget.result
    year, target = budget.year, now.inputs.target.year
    pace = sum(paces(now.inputs.holdings))

    def raised(to: int) -> int:
        return round(pace * (1 + now.inputs.salary_growth) ** (to - year))

    rows: list[tuple[str, str, str]] = [
        (f"Money into these accounts, {year}", francs(raised(year)), francs(budget.money_in[year]))
    ]
    if budget.after:
        rows.append(
            (
                f"The same in {budget.after}, the planned payments over",
                francs(raised(budget.after)),
                francs(budget.money_in[budget.after]),
            )
        )
    a, b = now.target, then.target
    rows += [
        (
            f"Counted accounts, end {target}",
            francs(a.projected_minor),
            francs(b.projected_minor),
        ),
        (f"Needed, end {target}", francs(a.needed_minor), francs(b.needed_minor)),
    ]
    widths = (COLUMNS[0] + COLUMNS[1] + COLUMNS[2] + 80, 140, 140)

    def cells(
        texts: tuple[str, ...], colours: tuple[str | None, ...], bold: bool
    ) -> list[ft.Control]:
        return [
            text_cell(t, w, right=i > 0, color=c, bold=bold)
            for i, (t, w, c) in enumerate(zip(texts, widths, colours, strict=True))
        ]

    titles = ("Baseline", "Today's pace", f"{year} budget")
    gaps = (now.gap_minor, then.gap_minor)
    return [
        header_row(
            [
                text_cell(t, w, muted=True, size=12, right=i > 0)
                for i, (t, w) in enumerate(zip(titles, widths, strict=True))
            ],
            WIDTH,
        ),
        *(line_row(cells(row, (None, None, None), False), WIDTH) for row in rows),
        line_row(
            cells(
                ("Ahead (+) or short (-)", *(signed(g) for g in gaps)),
                (None, *(RISE if g >= 0 else FALL for g in gaps)),
                True,
            ),
            WIDTH,
        ),
        note(
            f"With the {year} budget: what it leaves, less the loan's repayments, all put into "
            "the counted accounts: the pension fund, the standing orders, then the others as "
            "last year. Money kept in cash or in the goal accounts would make it later. Each "
            "year takes off its own planned payments; the rest grows with the Forecast."
        ),
    ]


def scenario_table(view: FreedomView) -> list[ft.Control]:
    year = view.baseline.inputs.target.year
    titles = (
        "Scenario",
        "Return (mix)",
        "Needed at 65",
        f"Needed end {year}",
        "At today's pace",
        "Gap",
        "Extra a year",
        "Reached",
    )
    rows: list[ft.Control] = [
        header_row(
            [
                text_cell(t, w, muted=True, size=12, right=i > 0)
                for i, (t, w) in enumerate(zip(titles, COLUMNS, strict=True))
            ],
            WIDTH,
        )
    ]
    for result in view.results:
        bold = result is view.baseline
        target = result.target
        gap = result.gap_minor
        values = (
            (result.name, None),
            (f"{result.mix_return:.1%}".replace("%", " %"), None),
            (francs(result.need_minor), None),
            (francs(target.needed_minor), None),
            (francs(target.projected_minor), None),
            (signed(gap), RISE if gap >= 0 else FALL),
            (francs(result.extra_per_year_minor), None),
            (reached_text(result), OK if result.reached else FALL),
        )
        rows.append(
            line_row(
                [
                    text_cell(text, w, bold=bold, right=i > 0, color=colour)
                    for i, ((text, colour), w) in enumerate(zip(values, COLUMNS, strict=True))
                ],
                WIDTH,
            )
        )
    return rows


def parameters(view: FreedomView) -> list[ft.Control]:
    s, base = view.settings, view.baseline
    i = base.inputs
    spending = (
        f"{francs(i.spending_minor)} a year today (typed)"
        if s.spending_minor is not None
        else f"{francs(i.spending_minor)} a year today (the last 12 months, "
        f"{view.first_month} to {view.last_month})"
    )
    if s.avs_monthly_minor:
        times = 13 if s.avs_13th else 12
        avs = (
            f"{francs(s.avs_monthly_minor)} x {times} = {francs(i.pension_minor)} a year today"
            f", {francs(base.pension_at_retirement_minor)} then"
            + ("" if s.avs_13th else " (13th pension not counted)")
        )
    else:
        avs = "none entered (the cautious case)"
    mandatory = (
        f"counted: {francs(sum(h.mandatory_minor for h in i.holdings))} a year until 65, worth "
        f"{francs(base.mandatory_at_retirement_minor)} at 65 from the target date"
        if s.count_mandatory
        else "not counted"
    )
    pace = ", ".join(
        f"{name} {signed(money_in)}" for name, _, _, money_in, _ in view.holdings if money_in
    )
    lines = [
        f"Target: {i.target:%d.%m.%Y}. Retirement: {s.retirement_age}, first pension "
        f"{i.retirement:%m.%Y} (from the birth date).",
        f"Spending in retirement: {spending}; raised by {i.inflation:.1%} a year (the "
        f"Forecast's inflation) to {francs(base.spending_at_retirement_minor)} in "
        f"{i.retirement.year}.",
        f"AVS pension: {avs}.",
        f"Withdrawal rate: {s.withdrawal_rate:.1%} (an assumption, for about 30 years)"
        f". Need at 65: {francs(base.need_minor)}, "
        f"{francs(base.need_today_minor)} in today's francs.",
        f"Pension contributions after Freedom: {mandatory}.",
        f"Accounts: {', '.join(s.groups)}. Today's pace, the money in over "
        f"{view.first_month} to {view.last_month}: {pace}.",
        "Amounts at 65 and on the target date include inflation. Returns: each account's "
        "Forecast rate in each scenario; the accounts keep their mix after Freedom.",
    ]
    return [note(line.replace("%", " %")) for line in lines]


def settings_form(ctx: AppContext, view: FreedomView | None) -> None:
    s = ctx.read(load_settings)
    today = date.today()
    default = view.spending_default_minor if view else None
    born = text_field(
        "Birth date (DD.MM.YYYY)",
        f"{s.birth_date:%d.%m.%Y}" if s.birth_date else "",
        width=220,
    )
    age = text_field("Retirement age", str(s.retirement_age), width=140)
    target = text_field("Target year", str(s.target(today).year), width=140)
    spending = text_field(
        "Spending a year (today's CHF)",
        "" if s.spending_minor is None else f"{s.spending_minor / 100:.2f}",
        width=320,
        hint_text=f"empty: the last 12 months ({francs(default)})" if default else "empty",
    )
    avs = text_field(
        "AVS a month (today's CHF)",
        "" if s.avs_monthly_minor is None else f"{s.avs_monthly_minor / 100:.2f}",
        width=260,
        hint_text="empty: none",
    )
    thirteenth = ft.Checkbox(label="Count the 13th AVS pension", value=s.avs_13th)
    rate = text_field("Withdrawal rate %", f"{s.withdrawal_rate * 100:g}", width=160)
    mandatory = ft.Checkbox(
        label="Count the pension contributions after Freedom (until 65)",
        value=s.count_mandatory,
    )
    groups = text_field("Balance sheet groups counted", ", ".join(s.groups), width=420)

    def save() -> bool:
        try:
            settings = replace(
                s,
                birth_date=parse_date(born.value) if (born.value or "").strip() else None,
                retirement_age=int(age.value or "65"),
                target_year=int(target.value or "0") or None,
                spending_minor=parse_amount(spending.value, allow_negative=False)
                if (spending.value or "").strip()
                else None,
                avs_monthly_minor=parse_amount(avs.value, allow_negative=False)
                if (avs.value or "").strip()
                else None,
                avs_13th=bool(thirteenth.value),
                withdrawal_rate=float((rate.value or "").replace(",", ".")) / 100,
                count_mandatory=bool(mandatory.value),
                groups=tuple(g.strip() for g in (groups.value or "").split(",") if g.strip()),
            )
        except ValueError as error:
            raise ValueError(f"Check the fields: {error}") from None
        ctx.change(lambda r: save_settings(r, settings), "Financial Freedom settings saved.")
        return True

    ctx.form(
        "Financial Freedom settings",
        [
            note("Kept in this computer's database only, never in the code repository."),
            ft.Row([born, age, target], wrap=True),
            spending,
            ft.Row([avs, thirteenth], wrap=True),
            rate,
            mandatory,
            groups,
        ],
        save,
    )


def freedom_section(ctx: AppContext) -> list[ft.Control]:
    def read(r: Repository) -> tuple[FreedomView | None, BudgetFreedom | None]:
        found = freedom_view(r)
        return found, budget_freedom(r, found) if found else None

    view, budget = ctx.read(read)

    def open_settings(_: Any) -> None:
        settings_form(ctx, view)

    head = ft.Row(
        [
            subheading("Financial Freedom"),
            ft.Text(
                "Coast FI: the counted accounts grow alone into what retirement needs",
                size=12,
                color=TEXT_SECONDARY,
                expand=True,
            ),
            other_action("Settings", ft.Icons.TUNE, open_settings),
        ],
        width=WIDTH,
    )
    if view is None:
        return [
            head,
            note(
                "Enter your birth date in the settings to compute it (it stays in this "
                "computer's database). A balance sheet is needed too."
            ),
        ]
    return [
        head,
        tiles(view, budget),
        *charts(ctx, view, budget),
        *(budget_table(view, budget) if budget else []),
        ft.Container(height=6),
        *scenario_table(view),
        ft.Container(height=6),
        stress_test(ctx, view, budget),
        ft.Container(height=6),
        *parameters(view),
    ]
