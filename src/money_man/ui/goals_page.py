"""Goals screen (docs/goals.md): the year's goals against their plan (Year, Quarter, Month
views), the plan and re-plan, adding, editing and importing goals, and the long-term goals."""

from datetime import date
from typing import Any

import flet as ft

from ..config import default_workbook_path
from ..data.goals_import import read_workbook_goals
from ..engine.forecast import BASELINE
from ..engine.goal_plan import AHEAD, BEHIND, ON_TRACK, REACHED
from ..engine.goals import (
    AT_MOST,
    FLOW_METRICS,
    METRICS,
    MONTHLY_METRICS,
    NEEDS_ACCOUNT,
    NEEDS_START,
    RATE_METRICS,
    YEARLY_ONLY,
    Goal,
)
from ..goal_board import (
    PLAN_FROM_DAY,
    Board,
    GoalLine,
    board_years,
    goal_board,
    make_plans,
    spending_categories,
)
from ..services.forecast import GoalView
from .charts import CATEGORICAL, section
from .forms import parse_amount, parse_date
from .overview import GRID, TEXT_PRIMARY, TEXT_SECONDARY
from .overview_model import format_chf
from .shell import AppContext, dropdown, heading, note, text_field

YEAR_KEY, VIEW_KEY = "goals_year", "goals_view"
VIEWS = ("Year", "Quarter", "Month")
LONG_TERM = "long"
ALL_SPENDING = "__all__"
NO_ACCOUNT = "__none__"
STATUS_LOOK = {  # the label carries the meaning; the colour only repeats it
    AHEAD: ("Ahead", "#1b64be"),
    ON_TRACK: ("On track", "#1b7f3b"),
    BEHIND: ("Behind", "#b3261e"),
    REACHED: ("Reached", "#1b7f3b"),
}


def _value(goal: Goal, minor: int, signed: bool = False) -> str:
    if goal.metric in RATE_METRICS:
        return f"{minor / 100:.1f} %"
    return format_chf(minor, signed=signed)


def _years(ctx: AppContext, today: date) -> list[int]:
    stored = ctx.read(lambda r: {g.year for g in r.goals() if g.year is not None})
    return sorted(set(board_years(today)) | stored)


def goals_page(ctx: AppContext) -> list[ft.Control]:
    today = date.today()
    years = _years(ctx, today)
    year = ctx.state.extra.get(YEAR_KEY, today.year)
    if year not in years:
        year = today.year
    shown = ctx.state.extra.get(VIEW_KEY, "Year")
    board = ctx.read(lambda r: goal_board(r, year, today))

    year_picker = dropdown("Year", [(str(y), str(y)) for y in years], str(year), 120)
    view_picker = dropdown("View", [(v, v) for v in VIEWS], shown, 140)

    def pick(key: str, convert):
        def handler(e: Any) -> None:
            ctx.state.extra[key] = convert(e.control.value)
            ctx.render()

        return handler

    year_picker.on_select = pick(YEAR_KEY, int)
    view_picker.on_select = pick(VIEW_KEY, str)
    controls: list[ft.Control] = [
        heading(f"Goals {year}"),
        ft.Row(
            [
                year_picker,
                view_picker,
                ft.OutlinedButton(
                    content="Add goal", icon=ft.Icons.ADD, on_click=lambda _: goal_dialog(ctx)
                ),
                ft.OutlinedButton(
                    content="Import goals from the workbook",
                    icon=ft.Icons.UPLOAD_FILE,
                    on_click=lambda _: import_goals(ctx),
                ),
            ],
            spacing=12,
            wrap=True,
        ),
    ]
    controls += _plan_banner(ctx, board)
    controls.append(ft.Divider(color=GRID))
    if not board.lines:
        controls.append(note(f"No goal for {year} yet: add one, or import the year's sheet."))
    for line in board.lines:
        controls.append(_goal_row(ctx, board, line, shown))
    controls.append(ft.Divider(color=GRID))
    controls += _long_term(ctx, board.long_term)
    controls.append(
        note(
            f"On track: within {board.tolerance:.0%} of the year's target change from the plan. "
            "A yearly goal is followed as its change since 1 January (a level, such as net "
            "worth, from the balance sheet on or before 1 January). Balance-sheet goals are "
            "read on the latest balance sheet; investment into an account up to today; "
            "investment and saving in all, money given and the monthly goals from the cash "
            "flow statement of each complete month."
        )
    )
    return controls


# --- The plan -----------------------------------------------------------------------------------


def _plan_banner(ctx: AppContext, board: Board) -> list[ft.Control]:
    controls: list[ft.Control] = []
    planned = [line for line in board.lines if line.plan is not None]
    if board.plan_made_on is not None:
        text = (
            f"Plan of {board.plan_made_on}, from the balance sheet of {board.plan_from} and the "
            "baseline forecast."
        )
        if board.year > board.today.year:
            text += (
                " Until 1 January, update it after a monthly update or a goal change: it is "
                "not counted as a re-plan."
            )
        if board.replans:
            text += f" Re-planned {board.replans} time(s)"
            text += f": {'; '.join(board.reasons)}." if board.reasons else "."
        controls.append(
            ft.Row(
                [
                    ft.Text(text, size=13, width=760),
                    ft.TextButton(
                        content="Update the plan",
                        icon=ft.Icons.REFRESH,
                        tooltip="Before 1 January the plan follows the latest balance sheet",
                        on_click=lambda _: ctx.change(
                            lambda r: make_plans(r, board.year, update=True),
                            lambda plans: f"Plan updated: {len(plans)} goal(s).",
                        ),
                    )
                    if board.year > board.today.year
                    else ft.TextButton(
                        content="Re-plan",
                        icon=ft.Icons.REFRESH,
                        on_click=lambda _: replan_dialog(ctx, board.year),
                    ),
                ],
                spacing=8,
            )
        )
    waiting = [g for g in board.unplanned if g.metric not in MONTHLY_METRICS]
    if waiting:
        names = ", ".join(g.name for g in waiting)
        if board.year > board.today.year:
            why = f"Plan {board.year} before 1 January, from December's balance sheet."
        elif planned:
            why = "Goals added since the plan: planned from the latest balance sheet."
        else:
            why = "Not planned yet: the plan starts from the latest balance sheet."
        controls.append(
            ft.Row(
                [
                    ft.Icon(ft.Icons.FLAG_OUTLINED, size=18, color=CATEGORICAL[0]),
                    ft.Text(f"{why} Without a plan: {names}.", size=13, width=700),
                    ft.FilledButton(
                        content="Make the plan",
                        icon=ft.Icons.TIMELINE,
                        on_click=lambda _: ctx.change(
                            lambda r: make_plans(r, board.year),
                            lambda plans: f"{len(plans)} goal(s) planned.",
                        ),
                    ),
                ],
                spacing=8,
            )
        )
    return controls


def replan_dialog(ctx: AppContext, year: int) -> None:
    reason = text_field("Why (required)", width=380)

    def save() -> bool:
        why = (reason.value or "").strip()
        if not why:
            raise ValueError("Give the reason: it is kept with the plan.")
        done = ctx.change(
            lambda r: make_plans(r, year, reason=why),
            lambda plans: f"{len(plans)} goal(s) re-planned.",
        )
        return done is not None

    ctx.form(
        f"Re-plan {year}",
        [
            reason,
            note(
                "The plan is remade from the latest balance sheet: what is already done is kept, "
                "the rest of the target is spread over the months left. The old plan is kept in "
                "the history. Re-plan for a real change (salary, a move), not to hide a gap."
            ),
        ],
        save,
    )


# --- One goal -----------------------------------------------------------------------------------


def _describe(goal: Goal, names: dict[str, str]) -> str:
    what = METRICS[goal.metric]
    if goal.account_id:
        what += f": {names.get(goal.account_id, '?')}"
    elif goal.metric == "invested":
        what += ": all (cash flow statement)"
    if goal.metric in ("spending_cap", "money_given"):
        what += f": {goal.category or 'all spending'}"
    return what


def _status_chip(state: str | None, gap: int | None, goal: Goal) -> ft.Control:
    if state is None:
        return ft.Text("No plan", size=12, color=TEXT_SECONDARY, width=170)
    label, colour = STATUS_LOOK[state]
    if gap is not None and state in (AHEAD, BEHIND):
        label += f" {_value(goal, abs(gap))}"
    return ft.Text(label, size=13, weight=ft.FontWeight.W_600, color=colour, width=170)


def _bar(line: GoalLine) -> ft.Control:
    share = 0.0
    if line.target_change:
        share = max(0.0, min(line.actual_change / line.target_change, 1.0))
    return ft.ProgressBar(value=share, width=220, color=CATEGORICAL[0], bgcolor=GRID)


def _year_details(line: GoalLine) -> list[str]:
    goal = line.goal
    texts: list[str] = []
    if line.expected_change is not None:
        texts.append(f"plan {_value(goal, line.shown(line.expected_change))} on {line.as_of}")
    if line.saved is not None:
        actual, plan = line.saved
        other = line.actual_change - actual
        text = f"saving and investment {format_chf(actual, signed=True)}"
        if plan is not None:
            text += f" (plan {format_chf(plan, signed=True)})"
        text += f" · market and other {format_chf(other, signed=True)}"
        if plan is not None and line.expected_change is not None:
            text += f" (plan {format_chf(line.expected_change - plan, signed=True)})"
        texts.append(text)
    if line.landing is not None:
        lo, base, hi = (
            line.shown(v) for v in (line.landing.low, line.landing.base, line.landing.high)
        )
        texts.append(
            f"landing 31 Dec {_value(goal, base)} (range {_value(goal, lo)} to {_value(goal, hi)})"
        )
    if line.needed_this_month is not None:
        texts.append(f"this month needs {format_chf(line.needed_this_month)}")
    if line.plan is not None and line.plan.linear and goal.metric != "money_given":
        texts.append("straight-line plan (the forecast's shape did not lead to the target)")
    return texts


def _monthly_details(line: GoalLine) -> list[str]:
    goal = line.goal
    parts = []
    for month, value in line.months:
        if value is None:
            parts.append(f"{month[5:]} -")
        else:
            parts.append(f"{month[5:]} {_value(goal, value)} {'✓' if goal.reached(value) else '✗'}")
    texts = [" · ".join(parts) if parts else "no complete month yet"]
    if line.year_value is not None:
        label = "year so far" if goal.metric in RATE_METRICS else "monthly average"
        texts.append(f"{label} {_value(goal, line.year_value)}")
    return texts


def _quarter_details(line: GoalLine, today: date) -> list[str]:
    goal = line.goal
    current = (today.month - 1) // 3
    texts = []
    for q in line.quarters:
        expected = _value(goal, line.shown(q.expected_change))
        if q.actual_change is not None:
            mark = "✓" if q.status in (AHEAD, ON_TRACK) else "✗"
            actual = _value(goal, line.shown(q.actual_change))
            texts.append(f"{q.label} plan {expected}, actual {actual} {mark}")
        elif q.end.year == today.year and int(q.label[1]) - 1 == current:
            texts.append(
                f"{q.label} (now) plan {expected} by {q.end}; "
                f"now {_value(goal, line.shown(line.actual_change))}"
            )
        else:
            texts.append(f"{q.label} plan {expected}")
    return texts


def _month_details(line: GoalLine) -> list[str]:
    goal = line.goal
    texts = []
    if line.month_expected is not None:
        texts.append(
            f"this month: plan {_value(goal, line.month_expected, signed=True)}, so far "
            f"{_value(goal, line.month_actual or 0, signed=True)}"
        )
    if line.needed_this_month is not None:
        texts.append(f"needs {format_chf(line.needed_this_month)} this month to stay on target")
    if texts:
        return texts
    if line.plan is not None and line.plan.year > line.as_of.year:
        return [f"the year starts on 1 January {line.plan.year}"]
    return ["no plan for this month: make the plan"]


def _goal_row(ctx: AppContext, board: Board, line: GoalLine, shown: str) -> ft.Control:
    goal = line.goal
    names = ctx.read(lambda r: {a.id: a.name for a in r.list_accounts()})
    if goal.metric in MONTHLY_METRICS:
        target = f"each month {'at most' if goal.metric in AT_MOST else 'at least'} " + (
            _value(goal, goal.target_minor)
        )
        details = _monthly_details(line)
        value = _value(goal, line.year_value) if line.year_value is not None else "-"
    else:
        target = f"target {_value(goal, goal.target_minor)}"
        if goal.stretch_minor is not None:
            target += f", stretch {_value(goal, goal.stretch_minor)}"
        value = _value(goal, line.shown(line.actual_change), signed=not line.is_level)
        if shown == "Quarter":
            details = _quarter_details(line, board.today)
        elif shown == "Month":
            details = _month_details(line)
        else:
            details = _year_details(line)
    return ft.Container(
        ft.Row(
            [
                ft.Column(
                    [
                        ft.Text(goal.name, size=14, weight=ft.FontWeight.W_600, color=TEXT_PRIMARY),
                        ft.Text(_describe(goal, names), size=12, color=TEXT_SECONDARY),
                        ft.Text(target, size=12, color=TEXT_SECONDARY),
                    ],
                    spacing=2,
                    width=250,
                ),
                ft.Column(
                    [ft.Text(value, size=16, weight=ft.FontWeight.W_600), _bar(line)],
                    spacing=4,
                    width=240,
                ),
                _status_chip(line.status, line.gap, goal),
                ft.Column(
                    [ft.Text(t, size=12, color=TEXT_SECONDARY) for t in details],
                    spacing=2,
                    expand=True,
                ),
                ft.IconButton(
                    icon=ft.Icons.EDIT_OUTLINED,
                    tooltip="Edit",
                    on_click=lambda _, g=goal: goal_dialog(ctx, g),
                ),
                ft.IconButton(
                    icon=ft.Icons.DELETE_OUTLINE,
                    tooltip="Delete",
                    on_click=lambda _, g=goal: ctx.confirm(
                        "Delete goal",
                        f"Delete the goal {g.name} and its plan?",
                        lambda: ctx.change(lambda r: r.delete_goal(g.id), "Deleted."),
                        "Delete",
                    ),
                ),
            ],
            spacing=12,
            vertical_alignment=ft.CrossAxisAlignment.START,
        ),
        padding=ft.Padding.symmetric(vertical=8),
        border=ft.Border.only(bottom=ft.BorderSide(1, GRID)),
    )


# --- Long-term goals ----------------------------------------------------------------------------


def _when(view: GoalView) -> str:
    goal = view.status.goal
    if view.reached_now:
        return f"Reached on {view.status.as_of}."
    if not view.target_month:
        return "No forecast."
    order = ["Pessimistic", BASELINE, "Optimistic"]
    text = "Reached in " + "; ".join(
        f"{name}: {view.target_month.get(name) or 'not within the horizon'}" for name in order
    )
    text += "."
    if goal.deadline is not None:
        base = view.target_month.get(BASELINE)
        late = base is None or base > goal.deadline.isoformat()[:7]
        text += f" Deadline {goal.deadline}" + (" (missed in the baseline)." if late else ".")
    return text


def _long_term(ctx: AppContext, views: list[GoalView]) -> list[ft.Control]:
    controls = section(
        "Long-term goals",
        "Goals over several years, without a plan: their progress on the latest balance sheet "
        "and the month each scenario of the Forecast screen reaches them.",
    )
    if not views:
        controls.append(note("None. Add one with no year."))
    for view in views:
        goal = view.status.goal
        controls.append(
            ft.Row(
                [
                    ft.Text(goal.name, size=14, weight=ft.FontWeight.W_600, width=250),
                    ft.Text(
                        f"{format_chf(view.status.current_minor)} of "
                        f"{format_chf(goal.target_minor)}",
                        size=13,
                        width=240,
                    ),
                    ft.Text(_when(view), size=12, expand=True),
                    ft.IconButton(
                        icon=ft.Icons.EDIT_OUTLINED,
                        tooltip="Edit",
                        on_click=lambda _, g=goal: goal_dialog(ctx, g),
                    ),
                    ft.IconButton(
                        icon=ft.Icons.DELETE_OUTLINE,
                        tooltip="Delete",
                        on_click=lambda _, g=goal: ctx.confirm(
                            "Delete goal",
                            f"Delete the goal {g.name}?",
                            lambda: ctx.change(lambda r: r.delete_goal(g.id), "Deleted."),
                            "Delete",
                        ),
                    ),
                ],
                spacing=12,
            )
        )
    return controls


# --- Adding, editing, importing -----------------------------------------------------------------


def _parse_target(text: str, metric: str) -> int:
    if metric in RATE_METRICS:
        raw = (text or "").replace("%", "").replace(",", ".").strip()
        try:
            return round(float(raw) * 100)
        except ValueError:
            raise ValueError(f"{text!r} is not a percentage.") from None
    return parse_amount(text)


def _shown_target(minor: int | None, metric: str) -> str:
    if minor is None:
        return ""
    return f"{minor / 100:.2f}" if metric not in RATE_METRICS else f"{minor / 100:g}"


def goal_dialog(ctx: AppContext, goal: Goal | None = None) -> None:
    today = date.today()
    accounts = ctx.read(lambda r: r.list_accounts(include_archived=False))
    categories = ctx.read(spending_categories)
    default_year = (
        today.year + 1 if today.month == 12 and today.day >= PLAN_FROM_DAY else today.year
    )
    years = [(str(y), str(y)) for y in range(today.year - 1, today.year + 3)]
    name = text_field("Name", goal.name if goal else "")
    metric = dropdown("Measure", list(METRICS.items()), goal.metric if goal else "net_worth", 320)
    year = dropdown(
        "Year",
        [(LONG_TERM, "Long-term (no year)"), *years],
        (str(goal.year) if goal.year else LONG_TERM) if goal else str(default_year),
        220,
    )
    account = dropdown(
        "Account (balance, growth, debt; investment: optional)",
        [(NO_ACCOUNT, "None (investment: all of it)"), *((a.id, a.name) for a in accounts)],
        (goal.account_id or NO_ACCOUNT) if goal else NO_ACCOUNT,
        420,
    )
    category = dropdown(
        "Category (spending cap, money given)",
        [(ALL_SPENDING, "All spending"), *((c, c) for c in categories)],
        (goal.category or ALL_SPENDING) if goal else ALL_SPENDING,
        380,
    )
    current = goal.metric if goal else "net_worth"
    target = text_field(
        "Target (CHF; a share: %)",
        _shown_target(goal.target_minor, current) if goal else "",
        width=260,
    )
    stretch = text_field(
        "Stretch target (optional)",
        _shown_target(goal.stretch_minor, current) if goal else "",
        width=260,
    )
    start = text_field(
        "Start (long-term increase or growth, YYYY-MM-DD)",
        goal.period_start.isoformat() if goal and goal.period_start and not goal.year else "",
        width=380,
    )
    deadline = text_field(
        "Deadline (long-term, YYYY-MM-DD, optional)",
        goal.deadline.isoformat() if goal and goal.deadline and not goal.year else "",
        width=380,
    )

    def save() -> bool:
        chosen = metric.value or "net_worth"
        stretch_text = (stretch.value or "").strip()
        start_text = (start.value or "").strip()
        deadline_text = (deadline.value or "").strip()
        picked_year = None if year.value == LONG_TERM else int(year.value or today.year)
        picked_category = None if category.value == ALL_SPENDING else category.value
        if chosen in YEARLY_ONLY and picked_year is None:
            raise ValueError(f"{METRICS[chosen]} is a goal of one year: choose the year.")
        new = Goal(
            goal.id if goal else "",
            name.value or "",
            chosen,
            None if account.value == NO_ACCOUNT else account.value,
            _parse_target(target.value or "", chosen),
            _parse_target(stretch_text, chosen) if stretch_text else None,
            parse_date(start_text) if start_text and picked_year is None else None,
            parse_date(deadline_text) if deadline_text and picked_year is None else None,
            goal.note if goal else None,
            picked_year,
            picked_category,
        )
        shown_before = ctx.state.extra.get(YEAR_KEY)
        if picked_year is not None:
            ctx.state.extra[YEAR_KEY] = picked_year  # show the goal's year after saving
        if ctx.change(lambda r: r.save_goal(new), f"{new.name.strip()} saved.") is None:
            ctx.state.extra[YEAR_KEY] = shown_before
            return False
        return True

    ctx.form(
        "Edit goal" if goal else "Add goal",
        [
            name,
            metric,
            year,
            account,
            category,
            target,
            stretch,
            start,
            deadline,
            note(
                "A yearly goal runs from 1 January to 31 December and gets a plan. The account is "
                f"used by: {', '.join(METRICS[m] for m in NEEDS_ACCOUNT)}; the category by the "
                f"spending cap and money given. {', '.join(METRICS[m] for m in FLOW_METRICS)} add "
                "up from 1 January. A debt or a spending cap is reached at most at the target. "
                f"Long-term: {', '.join(METRICS[m] for m in NEEDS_START)} need a start."
            ),
        ],
        save,
    )


def import_goals(ctx: AppContext) -> None:
    path = default_workbook_path()
    if not path.exists():
        ctx.notify(f"Workbook not found: {path}", error=True)
        return
    accounts = ctx.read(lambda r: [(a.id, a.name) for a in r.list_accounts(include_archived=False)])
    names = dict(accounts)
    try:
        staged = read_workbook_goals(path, accounts)
    except (OSError, ValueError) as error:
        ctx.notify(f"Could not read the workbook: {error}", error=True)
        return
    if staged is None or not staged.goals:
        ctx.notify("No 'YYYY Objectives' sheet with goals in the workbook.", error=True)
        return
    lines: list[ft.Control] = []
    for g in staged.goals:
        text = f"{g.name}: {METRICS[g.metric]}"
        if g.account_id:
            text += f" of {names.get(g.account_id, '?')}"
        text += f", target {format_chf(g.target_minor)}"
        if g.stretch_minor is not None:
            text += f", stretch {format_chf(g.stretch_minor)}"
        text += f", in {g.year}."
        lines.append(ft.Text(text, size=13))
    if staged.skipped:
        lines.append(
            note("Skipped (no measure or account found): " + "; ".join(staged.skipped) + ".")
        )
    lines.append(note("Importing again updates the same goals. A backup is made first."))
    ctx.form(
        f"Goals of {staged.year}",
        lines,
        lambda: (
            ctx.change(
                lambda r: r.commit_goals(staged.goals), f"{len(staged.goals)} goal(s) imported."
            )
            is not None
        ),
    )
