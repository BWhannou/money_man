"""Forecast screen: net worth by scenario over the horizon, goals with the month each scenario
reaches them, the assumptions, the allocation of the invested surplus, the valuation method
of each account, and a yearly audit per account (docs/forecast.md)."""

from dataclasses import replace
from datetime import date
from typing import Any

import flet as ft

from ..config import default_workbook_path
from ..data.goals_import import read_workbook_goals
from ..engine.forecast import (
    BASELINE,
    METHOD_LABELS,
    METHODS,
    RETURN_METHODS,
    SCENARIO_SHIFTS,
    Assumptions,
    ForecastInputs,
    ForecastResult,
    default_method,
    rate_for,
)
from ..engine.forecast_runs import ForecastRun
from ..engine.goals import METRICS, NEEDS_ACCOUNT, NEEDS_START, Goal
from ..services import (
    EMPLOYER_PENSION_KEY,
    GoalView,
    forecast_inputs,
    forecast_scenarios,
    goal_views,
)
from .charts import CATEGORICAL, legend, line_chart, section
from .forms import parse_amount, parse_date
from .overview import GRID, TEXT_SECONDARY, tile
from .overview_model import format_chf
from .shell import AppContext, dropdown, heading, money_cell, note, text_field

HORIZONS = (5, 10, 15, 20, 30)
WARN = "#b3261e"
DEFAULT_RATE = "default"


def _pct(value: float) -> str:
    return f"{value * 100:.2f}".rstrip("0").rstrip(".") + " %"


def _parse_pct(text: str | None, label: str) -> float:
    raw = (text or "").strip().replace("%", "").replace(",", ".").strip()
    try:
        return float(raw) / 100
    except ValueError:
        raise ValueError(f"{label}: {text!r} is not a percentage.") from None


def _color(index: int) -> str:
    return CATEGORICAL[index % len(CATEGORICAL)]


def forecast_page(ctx: AppContext) -> list[ft.Control]:
    controls: list[ft.Control] = [heading("Forecast")]
    inputs = ctx.read(forecast_inputs)
    if inputs is None:
        controls.append(note("No balance sheet yet: the forecast starts from the latest one."))
        return controls
    base = ctx.read(lambda r: r.forecast_assumptions())
    results = ctx.read(lambda r: forecast_scenarios(r, inputs))
    goals = ctx.read(lambda r: goal_views(r, results))

    horizon = dropdown(
        "Horizon", [(str(h), f"{h} years") for h in HORIZONS], str(base.horizon_years), 160
    )

    def set_horizon(e: Any) -> None:
        years = int(e.control.value)
        ctx.change(lambda r: r.save_forecast_assumptions(replace(base, horizon_years=years)))

    horizon.on_select = set_horizon
    controls.append(
        ft.Row(
            [
                horizon,
                note(
                    f"From the balance sheet of {inputs.start}, month by month to "
                    f"{results[0].months[-1]}. Amounts in today's CHF are not adjusted for "
                    "inflation."
                ),
            ],
            spacing=12,
        )
    )
    controls += _warnings(inputs, base, results)
    controls += _tiles(results)
    controls.append(ft.Divider(color=GRID))
    controls += _chart(results)
    controls += _table(results)
    controls.append(ft.Divider(color=GRID))
    controls += _goals(ctx, goals, inputs)
    controls.append(ft.Divider(color=GRID))
    controls += _assumptions(ctx, base)
    controls.append(ft.Divider(color=GRID))
    controls += _allocation(ctx, inputs, base)
    controls.append(ft.Divider(color=GRID))
    controls += _accounts(ctx, inputs, results)
    controls.append(ft.Divider(color=GRID))
    controls += _audit(ctx, inputs, results)
    controls.append(ft.Divider(color=GRID))
    controls += _employer_pension(ctx, inputs)
    controls.append(note(_runs_note(ctx.read(lambda r: r.forecast_runs()))))
    controls.append(note(_inputs_note(inputs)))
    return controls


# --- Results -------------------------------------------------------------------------------


def _warnings(
    inputs: ForecastInputs, base: Assumptions, results: list[ForecastResult]
) -> list[ft.Control]:
    texts: list[str] = []
    if not any(w > 0 for w in base.allocation.values()):
        texts.append(
            "No allocation yet: the surplus above the cash ceiling stays in the cash account. "
            "Set the weights under Allocation."
        )
    if inputs.cash_account_id is None:
        texts.append("No cash account: choose one on the Cash projection screen.")
    unset = [c.name for c in inputs.fixed_costs if c.kind == "saving" and not c.target_account_id]
    if unset:
        texts.append(
            f"Saving without an account ({', '.join(sorted(set(unset)))}): invested by the "
            "allocation. Set 'Paid into' on the Cash flow screen."
        )
    for r in results:
        if r.negative_cash_months:
            texts.append(
                f"{r.name}: the cash account goes below zero in {r.negative_cash_months[0]}."
            )
    return [
        ft.Row(
            [ft.Icon(ft.Icons.WARNING_AMBER, size=18, color=WARN), ft.Text(t, size=13, width=760)],
            spacing=8,
        )
        for t in texts
    ]


def _at(result: ForecastResult, months: int) -> int:
    return result.net_worth[min(months, len(result.net_worth)) - 1]


def _tiles(results: list[ForecastResult]) -> list[ft.Control]:
    base = next(r for r in results if r.name == BASELINE)
    low, high = results[0], results[2]
    n = len(base.months)
    tiles = [tile("Net worth now", format_chf(base.opening_net_worth), "latest balance sheet")]
    points = {m: label for m, label in ((12, "In 1 year"), (60, "In 5 years")) if m < n}
    points[n] = f"In {n // 12} years"
    for months, label in points.items():
        tiles.append(
            tile(
                label + " (baseline)",
                format_chf(_at(base, months)),
                f"{format_chf(_at(low, months))} to {format_chf(_at(high, months))}",
            )
        )
    return [ft.Row(tiles, spacing=12, wrap=True)]


def _chart(results: list[ForecastResult]) -> list[ft.Control]:
    controls = section(
        "Net worth by scenario",
        "Month-end net worth. Pessimistic and optimistic shift the returns, the salary growth "
        "and the spending growth of the baseline; saved scenarios use their own assumptions.",
    )
    months = results[0].months
    labels = {float(i): m[:4] for i, m in enumerate(months) if m.endswith("-01")}
    series = []
    for i, r in enumerate(results):
        points = [
            (float(k), nw / 100, f"{r.name} {m}: {format_chf(nw)}")
            for k, (m, nw) in enumerate(zip(r.months, r.net_worth, strict=True))
        ]
        series.append((r.name, points, _color(i), r.name != BASELINE and i > 2))
    controls.append(
        legend([(r.name, _color(i), format_chf(r.net_worth[-1])) for i, r in enumerate(results)])
    )
    controls.append(line_chart(series, labels, height=300))
    return controls


def _table(results: list[ForecastResult]) -> list[ft.Control]:
    years = sorted({int(m[:4]) for m in results[0].months})
    controls = section("Year-end net worth", "At December, or the last forecast month.")
    controls.append(
        ft.Row(
            [ft.Text("Year", width=70, size=12, color=TEXT_SECONDARY)]
            + [money_cell(r.name, 140, muted=True) for r in results],
            spacing=8,
        )
    )
    for year in years:
        controls.append(
            ft.Row(
                [ft.Text(str(year), width=70, size=13)]
                + [money_cell(format_chf(r.year_end(year) or 0), 140) for r in results],
                spacing=8,
            )
        )
    return controls


# --- Goals ---------------------------------------------------------------------------------


def _goal_value(view: GoalView) -> str:
    goal = view.status.goal
    text = f"{format_chf(view.status.current_minor)} of {format_chf(goal.target_minor)}"
    if goal.stretch_minor is not None:
        text += f" (stretch {format_chf(goal.stretch_minor)})"
    return text


def _when(view: GoalView, inputs: ForecastInputs, results_order: list[str]) -> str:
    goal = view.status.goal
    if view.reached_now:
        stretch = goal.stretch_minor is not None and goal.reached(
            view.status.current_minor, goal.stretch_minor
        )
        return "Reached" + (" (stretch too)" if stretch else "") + f" on {view.status.as_of}."
    if goal.deadline is not None and goal.deadline.isoformat()[:7] <= inputs.start.isoformat()[:7]:
        return (
            f"Not reached on {view.status.as_of}; its deadline {goal.deadline} comes before the "
            "forecast's first month."
        )
    if not view.target_month:
        return ""
    parts = [
        f"{name}: {view.target_month.get(name) or 'not within the horizon'}"
        for name in results_order
    ]
    text = "Reached in " + "; ".join(parts) + "."
    if view.stretch_month:
        text += (
            " Stretch: "
            + "; ".join(f"{name} {view.stretch_month.get(name) or '-'}" for name in results_order)
            + "."
        )
    if goal.deadline is not None:
        base = view.target_month.get(BASELINE)
        late = base is None or base > goal.deadline.isoformat()[:7]
        text += f" Deadline {goal.deadline}" + (" (missed in the baseline)." if late else ".")
    return text


def _goals(ctx: AppContext, goals: list[GoalView], inputs: ForecastInputs) -> list[ft.Control]:
    names = ctx.read(lambda r: {a.id: a.name for a in r.list_accounts()})
    order = ["Pessimistic", BASELINE, "Optimistic"]
    controls = section(
        "Goals",
        "Progress on the latest balance sheet, and the month each scenario reaches the goal. "
        "A growth or an increase counts from the balance sheet on or before its start.",
    )
    controls.append(
        ft.Row(
            [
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
        )
    )
    if not goals:
        controls.append(note("No goal yet."))
    for view in goals:
        goal = view.status.goal
        what = METRICS[goal.metric]
        if goal.account_id:
            what += f": {names.get(goal.account_id, '?')}"
        if goal.period_start:
            what += f" since {goal.period_start}"
        progress = view.status.progress
        controls.append(
            ft.Row(
                [
                    ft.Column(
                        [
                            ft.Text(goal.name, size=14, weight=ft.FontWeight.W_600),
                            ft.Text(what, size=12, color=TEXT_SECONDARY),
                        ],
                        spacing=2,
                        width=260,
                    ),
                    ft.Column(
                        [
                            ft.Text(_goal_value(view), size=13),
                            ft.ProgressBar(
                                value=max(0.0, min(progress, 1.0)) if progress is not None else 0,
                                width=240,
                                color=CATEGORICAL[0],
                                bgcolor=GRID,
                            ),
                        ],
                        spacing=4,
                        width=260,
                    ),
                    ft.Text(_when(view, inputs, order), size=12, width=420),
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
                vertical_alignment=ft.CrossAxisAlignment.START,
            )
        )
    return controls


def goal_dialog(ctx: AppContext, goal: Goal | None = None) -> None:
    accounts = ctx.read(lambda r: r.list_accounts(include_archived=False))
    name = text_field("Name", goal.name if goal else "")
    metric = dropdown("Measure", list(METRICS.items()), goal.metric if goal else "net_worth", 320)
    account = dropdown(
        "Account (balance, growth or debt)",
        [(a.id, a.name) for a in accounts],
        goal.account_id if goal else None,
        380,
    )
    target = text_field("Target (CHF)", f"{goal.target_minor / 100:.2f}" if goal else "", width=200)
    stretch = text_field(
        "Stretch target (CHF, optional)",
        f"{goal.stretch_minor / 100:.2f}" if goal and goal.stretch_minor is not None else "",
        width=260,
    )
    start = text_field(
        "Start of the period (YYYY-MM-DD; increase, growth)",
        goal.period_start.isoformat() if goal and goal.period_start else "",
        width=380,
    )
    deadline = text_field(
        "Deadline (YYYY-MM-DD, optional)",
        goal.deadline.isoformat() if goal and goal.deadline else "",
        width=260,
    )

    def save() -> bool:
        stretch_text = (stretch.value or "").strip()
        start_text = (start.value or "").strip()
        deadline_text = (deadline.value or "").strip()
        new = Goal(
            goal.id if goal else "",
            name.value or "",
            metric.value or "net_worth",
            account.value,
            parse_amount(target.value or ""),
            parse_amount(stretch_text) if stretch_text else None,
            parse_date(start_text) if start_text else None,
            parse_date(deadline_text) if deadline_text else None,
            goal.note if goal else None,
        )
        return ctx.change(lambda r: r.save_goal(new), f"{new.name.strip()} saved.") is not None

    ctx.form(
        "Edit goal" if goal else "Add goal",
        [
            name,
            metric,
            account,
            target,
            stretch,
            start,
            deadline,
            note(
                f"The account is used by: {', '.join(METRICS[m] for m in NEEDS_ACCOUNT)}. The "
                f"start, by: {', '.join(METRICS[m] for m in NEEDS_START)}. A debt goal is "
                "reached when the debt is at most the target."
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
        if g.period_start:
            text += f" since {g.period_start}"
        text += f", target {format_chf(g.target_minor)}"
        if g.stretch_minor is not None:
            text += f", stretch {format_chf(g.stretch_minor)}"
        text += f", by {g.deadline}."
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


# --- Assumptions and scenarios ---------------------------------------------------------------


def _assumptions(ctx: AppContext, base: Assumptions) -> list[ft.Control]:
    saved = ctx.read(lambda r: r.saved_scenarios())
    controls = section(
        "Assumptions",
        "Yearly rates of the baseline. Pessimistic and optimistic add the shifts shown.",
    )
    rows = [("Salary growth", base.salary_growth, "salary_growth")]
    rows.append(("Spending growth (inflation)", base.spending_growth, "spending_growth"))
    rows.append(("Interest rates: change", base.interest_shift, "interest_shift"))
    rows += [(METHOD_LABELS[m], base.returns.get(m, 0.0), m) for m in RETURN_METHODS]
    controls.append(
        ft.Row(
            [ft.Text("", width=240)]
            + [money_cell(n, 110, muted=True) for n in ("Pessimistic", BASELINE, "Optimistic")],
            spacing=8,
        )
    )
    for label, value, key in rows:
        cells = []
        for name in ("Pessimistic", BASELINE, "Optimistic"):
            shift = SCENARIO_SHIFTS.get(name)
            delta = 0.0
            if shift is not None:
                delta = shift["returns"].get(key, shift.get(key, 0.0))
            cells.append(money_cell(_pct(value + delta), 110, muted=name != BASELINE))
        controls.append(ft.Row([ft.Text(label, width=240, size=13), *cells], spacing=8))
    controls.append(
        ft.Row(
            [
                ft.OutlinedButton(
                    content="Edit assumptions",
                    icon=ft.Icons.TUNE,
                    on_click=lambda _: assumptions_dialog(ctx, base),
                ),
                ft.OutlinedButton(
                    content="Save as a scenario",
                    icon=ft.Icons.BOOKMARK_ADD_OUTLINED,
                    on_click=lambda _: assumptions_dialog(ctx, base, as_scenario=True),
                ),
            ],
            spacing=12,
        )
    )
    if saved:
        controls.append(note("Saved scenarios (shown in the chart and the tables):"))
    for scenario_id, name, a in saved:
        controls.append(
            ft.Row(
                [
                    ft.Text(name, width=200, size=13),
                    ft.Text(
                        f"salary {_pct(a.salary_growth)}, spending {_pct(a.spending_growth)}, "
                        f"equities {_pct(a.returns.get('equities', 0.0))}",
                        size=12,
                        color=TEXT_SECONDARY,
                        width=420,
                    ),
                    ft.TextButton(
                        content="Edit",
                        on_click=lambda _, n=name, a=a: assumptions_dialog(
                            ctx, a, as_scenario=True, scenario_name=n
                        ),
                    ),
                    ft.IconButton(
                        icon=ft.Icons.DELETE_OUTLINE,
                        tooltip="Delete",
                        on_click=lambda _, sid=scenario_id: ctx.change(
                            lambda r: r.delete_scenario(sid), "Deleted."
                        ),
                    ),
                ],
                spacing=8,
            )
        )
    return controls


def assumptions_dialog(
    ctx: AppContext, base: Assumptions, as_scenario: bool = False, scenario_name: str = ""
) -> None:
    name = text_field("Scenario name", scenario_name)
    salary = text_field("Salary growth (% a year)", _pct(base.salary_growth), width=220)
    spending = text_field("Spending growth (% a year)", _pct(base.spending_growth), width=220)
    interest = text_field("Interest rates: change (% points)", _pct(base.interest_shift), width=260)
    returns = {
        m: text_field(f"{METHOD_LABELS[m]} (% a year)", _pct(base.returns.get(m, 0.0)), width=260)
        for m in RETURN_METHODS
    }

    def save() -> bool:
        new = replace(
            base,
            salary_growth=_parse_pct(salary.value, "Salary growth"),
            spending_growth=_parse_pct(spending.value, "Spending growth"),
            interest_shift=_parse_pct(interest.value, "Interest change"),
            returns=dict(base.returns)
            | {m: _parse_pct(f.value, METHOD_LABELS[m]) for m, f in returns.items()},
        )
        if as_scenario:
            title = (name.value or "").strip()
            return ctx.change(lambda r: r.save_scenario(title, new), f"{title} saved.") is not None
        return ctx.change(lambda r: r.save_forecast_assumptions(new) or True, "Saved.") is not None

    fields: list[ft.Control] = [name] if as_scenario else []
    fields += [salary, spending, interest, *returns.values()]
    fields.append(
        note(
            "Interest accounts earn the rate in their name, e.g. 'Livret A (3%)', or the rate "
            "set on the account, plus the change. A saved scenario keeps the allocation and "
            "horizon of the moment; it is not shifted."
        )
    )
    ctx.form("Save as a scenario" if as_scenario else "Edit assumptions", fields, save)


# --- Allocation ----------------------------------------------------------------------------


def _eligible(inputs: ForecastInputs) -> list:
    return [
        a
        for a in inputs.accounts
        if a.is_asset and a.id != inputs.cash_account_id and a.method != "loan"
    ]


def _allocation(ctx: AppContext, inputs: ForecastInputs, base: Assumptions) -> list[ft.Control]:
    controls = section(
        "Allocation",
        "Where the surplus of the cash account goes each month: above 1.1 x the average "
        "monthly outflow of the next 12 months, split by these weights.",
    )
    names = {a.id: a.name for a in inputs.accounts}
    weights = {k: w for k, w in base.allocation.items() if w > 0 and k in names}
    total = sum(weights.values())
    for account_id, weight in sorted(weights.items(), key=lambda kv: -kv[1]):
        controls.append(
            ft.Row(
                [
                    ft.Text(names[account_id], width=260, size=13),
                    money_cell(f"{weight / total * 100:.0f} %", 80),
                ],
                spacing=8,
            )
        )
    if not weights:
        controls.append(note("No weight yet: the surplus stays in the cash account."))
    controls.append(
        ft.OutlinedButton(
            content="Set the weights",
            icon=ft.Icons.PIE_CHART_OUTLINE,
            on_click=lambda _: allocation_dialog(ctx, inputs, base),
        )
    )
    return controls


def allocation_dialog(ctx: AppContext, inputs: ForecastInputs, base: Assumptions) -> None:
    fields = {
        a.id: text_field(
            a.name,
            f"{base.allocation[a.id]:g}" if base.allocation.get(a.id) else "",
            width=300,
        )
        for a in _eligible(inputs)
    }

    def save() -> bool:
        weights: dict[str, float] = {}
        for account_id, f in fields.items():
            raw = (f.value or "").strip().replace(",", ".").replace("%", "")
            if not raw:
                continue
            try:
                value = float(raw)
            except ValueError:
                raise ValueError(f"{raw!r} is not a number.") from None
            if value < 0:
                raise ValueError("A weight cannot be negative.")
            if value:
                weights[account_id] = value
        new = replace(base, allocation=weights)
        done = ctx.change(lambda r: r.save_forecast_assumptions(new) or True, "Allocation saved.")
        return done is not None

    ctx.form(
        "Allocation weights",
        [
            note("Any numbers (e.g. percentages); each account gets its share of the total."),
            ft.Column(list(fields.values()), spacing=8, scroll=ft.ScrollMode.AUTO, height=420),
        ],
        save,
    )


# --- Accounts and audit ----------------------------------------------------------------------


def _accounts(
    ctx: AppContext, inputs: ForecastInputs, results: list[ForecastResult]
) -> list[ft.Control]:
    base = next(r for r in results if r.name == BASELINE)
    types = ctx.read(lambda r: {a.id: a.account_type for a in r.list_accounts()})
    controls = section(
        "Accounts",
        "How each account grows: by its method's rate in the scenario, or by a rate set on "
        "the account. The SCPI loan follows its schedule; 'Unchanged' stays flat.",
    )
    controls.append(
        ft.Row(
            [
                ft.Text("Account", width=260, size=12, color=TEXT_SECONDARY),
                ft.Text("Method", width=200, size=12, color=TEXT_SECONDARY),
                money_cell("Rate (baseline)", 120, muted=True),
                money_cell("Now", 130, muted=True),
                money_cell(f"In {len(base.months) // 12} years", 140, muted=True),
            ],
            spacing=8,
        )
    )
    for acc in inputs.accounts:
        own = acc.method != default_method(types.get(acc.id, ""), acc.name) or acc.rate is not None
        rate = rate_for(acc, base.assumptions)
        controls.append(
            ft.Row(
                [
                    ft.Text(acc.name, width=260, size=13),
                    ft.Text(
                        METHOD_LABELS[acc.method] + (" (set)" if own else ""),
                        width=200,
                        size=13,
                    ),
                    money_cell(_pct(rate) if acc.method not in ("loan", "flat") else "-", 120),
                    money_cell(format_chf(acc.opening_minor), 130),
                    money_cell(format_chf(base.balances[-1].get(acc.id, 0)), 140),
                    ft.TextButton(
                        content="Change", on_click=lambda _, a=acc: method_dialog(ctx, a)
                    ),
                ],
                spacing=8,
            )
        )
    return controls


def method_dialog(ctx: AppContext, account) -> None:
    method = dropdown("Method", [(m, METHOD_LABELS[m]) for m in METHODS], account.method, 320)
    rate = text_field(
        "Own yearly rate (%, blank: the scenario's)",
        _pct(account.rate) if account.rate is not None else "",
        width=320,
    )

    def save() -> bool:
        text = (rate.value or "").strip()
        value = _parse_pct(text, "Rate") if text else None
        chosen = method.value or account.method
        return (
            ctx.change(
                lambda r: r.set_account_valuation(account.id, chosen, value) or True,
                f"{account.name}: saved.",
            )
            is not None
        )

    reset = ft.TextButton(
        content="Back to the default",
        on_click=lambda _: ctx.change(
            lambda r: r.clear_account_valuation(account.id), f"{account.name}: default."
        ),
    )
    ctx.form(
        f"Growth: {account.name}",
        [
            method,
            rate,
            note(
                "An own rate replaces the scenario's for this account in every scenario "
                "(interest accounts still get the interest change)."
            ),
        ],
        save,
        [reset],
    )


def _audit(
    ctx: AppContext, inputs: ForecastInputs, results: list[ForecastResult]
) -> list[ft.Control]:
    years = sorted({int(m[:4]) for m in results[0].months})
    names = [r.name for r in results]
    year = ctx.state.extra.get("forecast_year")
    year = year if year in years else years[0]
    name = ctx.state.extra.get("forecast_scenario")
    name = name if name in names else BASELINE
    result = next(r for r in results if r.name == name)

    def pick(key: str, cast):
        def handler(e: Any) -> None:
            ctx.state.extra[key] = cast(e.control.value)
            ctx.render()

        return handler

    year_picker = dropdown("Year", [(str(y), str(y)) for y in years], str(year), 120)
    year_picker.on_select = pick("forecast_year", int)
    scenario_picker = dropdown("Scenario", [(n, n) for n in names], name, 200)
    scenario_picker.on_select = pick("forecast_scenario", str)
    controls = section(
        "Audit by account",
        "One year's movements. In net-worth terms: a debt is negative, so repaying it is a "
        "transfer in. Closing = opening + income + transfers in - transfers out - spending + "
        "valuation.",
    )
    controls.append(ft.Row([year_picker, scenario_picker], spacing=12))
    heads = ("Opening", "Income", "Transfers in", "Transfers out", "Spending", "Valuation")
    controls.append(
        ft.Row(
            [ft.Text("Account", width=220, size=12, color=TEXT_SECONDARY)]
            + [money_cell(h, 110, muted=True) for h in (*heads, "Closing")],
            spacing=6,
        )
    )
    totals = [0] * 7
    for acc in inputs.accounts:
        a = result.audit.get((year, acc.id))
        if a is None:
            continue
        values = (
            a.opening,
            a.income,
            a.transfers_in,
            a.transfers_out,
            a.spending,
            a.valuation,
            a.closing,
        )
        if not any(values):
            continue
        totals = [t + v for t, v in zip(totals, values, strict=True)]
        controls.append(
            ft.Row(
                [ft.Text(acc.name, width=220, size=13)]
                + [money_cell(format_chf(v) if v else "-", 110) for v in values],
                spacing=6,
            )
        )
    controls.append(
        ft.Row(
            [ft.Text("Net worth", width=220, size=13, weight=ft.FontWeight.W_600)]
            + [money_cell(format_chf(v), 110, bold=True) for v in totals],
            spacing=6,
        )
    )
    return controls


def _employer_pension(ctx: AppContext, inputs: ForecastInputs) -> list[ft.Control]:
    amount = inputs.employer_pension_minor
    text = (
        f"Employer's pension contribution: {format_chf(amount)} a month into "
        + ("pillar 2" if inputs.pension_account_id else "no account (no Pillar 2 account found)")
        + ", growing with the salary. From the pension fund's insurance certificate "
        "(monthly old-age credit less your own contribution); it is not on the payslip."
        if amount
        else "Employer's pension contribution: not set, so pillar 2 grows only by your own "
        "contribution. Enter it from the pension fund's insurance certificate."
    )
    return [
        ft.Row(
            [
                ft.Text(text, size=13, width=700),
                ft.TextButton(
                    content="Edit",
                    icon=ft.Icons.EDIT,
                    on_click=lambda _: employer_dialog(ctx, amount),
                ),
            ],
            spacing=8,
        )
    ]


def employer_dialog(ctx: AppContext, amount_minor: int) -> None:
    field = text_field(
        "Employer's contribution (CHF a month)",
        f"{amount_minor / 100:.2f}" if amount_minor else "",
        width=280,
    )

    def save() -> bool:
        raw = (field.value or "").strip()
        value = parse_amount(raw) if raw else 0
        if value < 0:
            raise ValueError("The contribution cannot be negative.")
        ctx.change(
            lambda r: r.set_setting(EMPLOYER_PENSION_KEY, str(value) if value else None),
            "Employer's pension contribution saved.",
        )
        return True

    ctx.form(
        "Employer's pension contribution",
        [
            field,
            note(
                "Insurance certificate of the pension fund: monthly old-age credit less your "
                "own monthly contribution. Empty or 0: left out."
            ),
        ],
        save,
    )


def _runs_note(runs: list[ForecastRun]) -> str:
    if not runs:
        return (
            "Forecast runs kept: none yet. Each Monthly update stores the baseline forecast "
            "from its balance sheet (24 months), to compare later with what happened."
        )
    last = runs[-1]
    return (
        f"Forecast runs kept: {len(runs)}, from {runs[0].snapshot_date} to "
        f"{last.snapshot_date}. The latest expects {format_chf(last.months[-1].net_worth_minor)} "
        f"in {last.months[-1].month}. Each Monthly update stores one; earlier ones stay as made."
    )


def _inputs_note(inputs: ForecastInputs) -> str:
    parts = [
        f"Monthly net pay {format_chf(inputs.salary_minor)} (latest payslip)",
    ]
    if inputs.bonus:
        parts.append(f"bonus {format_chf(inputs.bonus[1])} in month {inputs.bonus[0]}")
    parts += [
        f"pension contribution {format_chf(inputs.pension_minor)} and equity-plan "
        f"contribution {format_chf(inputs.equity_minor)} a month (median of the last 12 "
        "payslips)",
        f"the employer's pension contribution {format_chf(inputs.employer_pension_minor)} a "
        "month (pension fund certificate)",
        f"card spending {format_chf(inputs.card_minor)} a month (last 3 complete months)",
        f"SCPI distributions {format_chf(inputs.scpi_monthly_minor)} a month (last 12 months)",
        "fixed costs as entered on the Cash flow screen",
    ]
    if inputs.loan_months:
        parts.append("the SCPI loan by its schedule at the latest EUR/CHF rate")
    if inputs.vesting:
        total = sum(v for _, v in inputs.vesting)
        parts.append(
            f"matching shares vesting: {format_chf(total)} after withholding at today's price, "
            "grown at the employer-shares rate"
        )
    parts.append(
        "salary and contributions step up by the salary growth every 12 months, spending by "
        "the spending growth"
    )
    return "Inputs: " + "; ".join(parts) + f". Today: {date.today()}."
