"""The Goals screen's service and screen (docs/goals.md): plans made before and during the
year, actual values, re-plans, the checklist step, and the migration. Invented figures."""

from datetime import date
from pathlib import Path

import flet as ft
import pytest
from test_forecast_store import _setup
from test_ui_headless import app, find, press, view, walk  # noqa: F401

from money_man.checklist import DONE, TODO, month_checklist
from money_man.data.database import MIGRATIONS, Database
from money_man.data.errors import RefusedChangeError
from money_man.data.repository import Repository
from money_man.engine.forecast import Assumptions
from money_man.engine.goal_plan import ON_TRACK
from money_man.engine.goals import yearly_goal
from money_man.goal_board import goal_board, make_plans
from money_man.models.account import AccountSide
from money_man.models.month import Month
from money_man.services.cash_flow import EMPLOYER_PENSION_KEY

M = Month.parse

TODAY = date(2026, 12, 16)


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "m.sqlite3", backup_dir=tmp_path / "b") as database:
        database.migrate()
        repository = Repository(database)
        ids = _setup(repository)
        repository.save_forecast_assumptions(Assumptions(allocation={ids["fund"]: 1.0}))
        yield repository, ids


def test_migration_turns_calendar_year_goals_into_yearly_goals(tmp_path: Path) -> None:
    with Database(tmp_path / "m.sqlite3", backup_dir=tmp_path / "b") as database:
        database.migrate([m for m in MIGRATIONS if m[0] < "019"])
        database.connection.executescript(
            "INSERT INTO goals(id, name, metric, target_minor, period_start, deadline) VALUES "
            "('a', 'NW', 'net_worth_increase', 1, '2026-01-01', '2026-12-31'), "
            "('b', 'Big', 'net_worth', 1, NULL, '2030-06-30');"
        )
        database.migrate()
        goals = {g.id: g for g in Repository(database).goals()}
    assert goals["a"].year == 2026 and goals["b"].year is None


def test_plan_before_the_year(repo) -> None:
    repository, ids = repo
    nw = repository.save_goal(yearly_goal("", "NW", "net_worth_increase", 2027, 40000_00))
    inv = repository.save_goal(yearly_goal("", "Invest", "invested", 2027, 12000_00))
    rate = repository.save_goal(yearly_goal("", "Rate", "saving_rate", 2027, 3500))
    given = repository.save_goal(
        yearly_goal("", "Family", "money_given", 2027, 2400_00, category="Housing")
    )
    plans = {p.goal_id: p for p in make_plans(repository, 2027, TODAY)}
    assert set(plans) == {nw, inv, given}  # a monthly goal needs no plan
    for plan in plans.values():
        assert plan.months == tuple(Month(2027, m) for m in range(1, 13))
        assert plan.start_change_minor == 0 and plan.from_date == date(2026, 11, 30)
    assert plans[nw].saved_path is not None and plans[given].linear
    assert make_plans(repository, 2027, TODAY) == []  # already planned

    board = goal_board(repository, 2027, TODAY)
    lines = {line.goal.id: line for line in board.lines}
    assert board.plan_made_on == TODAY and board.unplanned == []
    assert lines[nw].expected_change == 0 and lines[nw].landing is not None
    assert lines[nw].landing.low < lines[nw].landing.base < lines[nw].landing.high
    # The forecast puts 600 a month into pillar 3a, and the surplus into the fund.
    assert plans[inv].expected_month_end(12000_00, Month(2027, 12)) == 12000_00
    assert lines[rate].plan is None and lines[rate].months == ()

    # A re-plan during the year keeps the old one and says why.
    march = date(2027, 3, 1)
    make_plans(repository, 2027, march, reason="Salary change")
    board = goal_board(repository, 2027, march)
    assert board.replans == 1 and board.reasons == ["Salary change"]
    repository.delete_goal(nw)
    assert nw not in repository.goal_plans(2027)


def test_plan_during_the_year_and_actual_values(repo) -> None:
    repository, ids = repo
    nw = repository.save_goal(yearly_goal("", "NW", "net_worth_increase", 2026, 100000_00))
    inv = repository.save_goal(yearly_goal("", "Invest", "invested", 2026, 9000_00))
    rate = repository.save_goal(yearly_goal("", "Rate", "saving_rate", 2026, 2000))
    plans = {p.goal_id: p for p in make_plans(repository, 2026, TODAY)}
    # Net worth 15'000 on 31 Dec 2025, 102'000 on 30 Nov 2026: 87'000 done when planned.
    assert plans[nw].start_change_minor == 87000_00 and plans[nw].months == (Month(2026, 12),)

    board = goal_board(repository, 2026, TODAY)
    assert board.replans == 0  # a first plan made during the year is not a re-plan
    lines = {line.goal.id: line for line in board.lines}
    line = lines[nw]
    assert line.as_of == date(2026, 11, 30) and line.actual_change == 87000_00
    assert line.expected_change == 87000_00 and line.status == ON_TRACK
    assert line.quarters[2].actual_change is not None  # Q3 is over
    # All investment, from the cash flow statement of January to November: pension 400,
    # equity plan 300 and pillar 3a 600 a month.
    assert lines[inv].actual_change == 11 * 1300_00 and lines[inv].status == "reached"
    assert lines[inv].needed_this_month == 0
    # The saving rate of each month with a payslip: January to November.
    months = lines[rate].months
    assert [m for m, _ in months] == [Month(2026, m) for m in range(1, 12)]
    assert all(v is not None and v > 0 for _, v in months)


def test_a_year_out_of_reach_cannot_be_planned(repo) -> None:
    repository, _ = repo
    repository.save_goal(yearly_goal("", "Old", "net_worth_increase", 2025, 1_00))
    with pytest.raises(RefusedChangeError):
        make_plans(repository, 2025, TODAY)


def test_checklist_asks_for_next_years_plan_in_december(repo) -> None:
    repository, _ = repo
    steps = {s.key: s for s in month_checklist(repository, Month(2026, 12), TODAY)}
    assert steps["plan_next"].status == TODO and "No goal for 2027" in steps["plan_next"].detail
    repository.save_goal(yearly_goal("", "Invest", "invested", 2027, 12000_00))
    assert {s.key: s for s in month_checklist(repository, Month(2026, 12), TODAY)}[
        "plan_next"
    ].status == TODO
    make_plans(repository, 2027, TODAY)
    steps = {s.key: s for s in month_checklist(repository, Month(2026, 12), TODAY)}
    assert steps["plan_next"].status == DONE
    assert "plan_next" not in {s.key for s in month_checklist(repository, Month(2026, 11), TODAY)}


def test_goals_screen_makes_the_plan_and_switches_views(app) -> None:  # noqa: F811
    context, page, _ = app
    context.show(view("Goals"))
    press(find(context.body.content, ft.OutlinedButton, "Add goal"))
    find(page.open_alert, ft.TextField, "Name").value = "Grow"
    find(page.open_alert, ft.Dropdown, "Year").value = str(date.today().year)
    find(page.open_alert, ft.TextField, "Target (CHF)").value = "10'000"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "Grow saved."

    press(find(context.body.content, ft.FilledButton, "Make the plan"))
    assert page.last_message == "1 goal(s) planned."
    texts = [str(c.value) for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert any(t.startswith("Plan of ") for t in texts)

    for shown in ("Quarter", "Month"):
        context.state.extra["goals_view"] = shown
        context.render()
        assert context.body.content is not None

    press(find(context.body.content, ft.TextButton, "Re-plan"))
    press(find(page.open_alert, ft.FilledButton, "Save"))  # no reason: refused
    assert "reason" in page.last_message and page.open_alerts
    find(page.open_alert, ft.TextField, "Why (required)").value = "New job"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "1 goal(s) re-planned."


def test_the_goal_form_shows_the_unit_of_the_measure(app) -> None:  # noqa: F811
    context, page, _ = app
    context.show(view("Goals"))
    press(find(context.body.content, ft.OutlinedButton, "Add goal"))
    form = page.open_alert
    find(form, ft.TextField, "Name").value = "Invest"
    find(form, ft.Dropdown, "Year").value = str(date.today().year)
    assert all((o.key or "").isdigit() for o in find(form, ft.Dropdown, "Year").options)
    measure = find(form, ft.Dropdown, "Measure")
    measure.value = "invested"
    measure.on_select(None)
    find(form, ft.TextField, "Target (CHF)").value = "40 %"
    press(find(form, ft.FilledButton, "Save"))
    assert "choose 'Investment, in % of income'" in page.last_message
    assert find(form, ft.TextField, "Target (CHF)").error == page.last_message

    measure.value = "investment_rate"
    measure.on_select(None)
    target = find(form, ft.TextField, "Target (%)")
    target.value = "45000"
    press(find(form, ft.FilledButton, "Save"))
    assert "between 0 and 100" in page.last_message
    target.value = "40 %"
    find(form, ft.TextField, "Stretch target (%, optional)").value = "42"
    press(find(form, ft.FilledButton, "Save"))
    assert page.last_message == "Invest saved."
    goal = next(g for g in context.read(lambda r: r.goals()) if g.name == "Invest")
    assert (goal.metric, goal.target_minor, goal.stretch_minor) == ("investment_rate", 4000, 4200)


def test_spending_cap_on_the_card_total(repo) -> None:
    from money_man.goal_board import CARD_TOTAL, Actuals, spending_categories

    repository, _ = repo
    assert spending_categories(repository)[0] == CARD_TOTAL
    goal = repository.save_goal(
        yearly_goal("", "Card", "spending_cap", 2026, 1200_00, category=CARD_TOTAL)
    )
    actuals = Actuals(repository, 2026, TODAY)
    line = next(g for g in goal_board(repository, 2026, TODAY).lines if g.goal.id == goal)
    # No card statement in the fixture: 0 a month, while all spending holds the rent.
    assert all(v == 0 for _, v in line.months)
    assert actuals.spent(Month(2026, 3), None) == 2000_00


def test_money_invested_into_one_account(repo) -> None:
    repository, ids = repo
    equity = repository.create_account("UBS shares", AccountSide.ASSET, "employee_equity", "Shares")
    repository.set_balance(date(2026, 11, 30), equity, 30000_00)
    from money_man.goal_board import Actuals

    repository.set_setting(EMPLOYER_PENSION_KEY, "517_50".replace("_", ""))
    actuals = Actuals(repository, 2026, TODAY)
    actuals.equity_id = equity  # the fixture has no equity-plan import
    # Pillar 3a: its 600 a month only; the fund: nothing.
    assert actuals.invested_on(ids["p3"], TODAY) == 12 * 600_00
    assert actuals.invested_on(ids["fund"], TODAY) == 0
    # The employee-equity account: the payslips' 300 a month (January to November 2026).
    assert actuals.invested_on(equity, TODAY) == 11 * 300_00
    # Pillar 2: the payslips' 400 and the employer's 517.50.
    assert actuals.pension_id == ids["p2"]
    assert actuals.invested_on(ids["p2"], TODAY) == 11 * (400_00 + 517_50)
    # Without an account: the cash flow statement's investment, employer's money included.
    everything = yearly_goal("", "All", "invested", 2026, 1_00)
    assert actuals.change_on(everything, TODAY) == 11 * (400_00 + 517_50 + 300_00 + 600_00)


def test_plan_follows_one_account_and_updates_before_the_year(repo) -> None:
    repository, ids = repo
    p3 = repository.save_goal(
        yearly_goal("", "3a", "invested", 2027, 7200_00, account_id=ids["p3"])
    )
    fund = repository.save_goal(
        yearly_goal("", "Fund", "invested", 2027, 30000_00, account_id=ids["fund"])
    )
    goals = {g.id: g for g in repository.goals()}
    assert goals[p3].account_id == ids["p3"]
    plans = {p.goal_id: p for p in make_plans(repository, 2027, TODAY)}
    # 600 every month into pillar 3a: a straight path; the fund gets the surplus.
    assert plans[p3].expected_month_end(7200_00, Month(2027, 6)) == 3600_00
    assert plans[p3].shares != plans[fund].shares

    # Before 1 January the plan is updated, not re-planned.
    repository.set_balance(date(2026, 12, 15), ids["cash"], 9000_00)
    updated = make_plans(repository, 2027, TODAY, update=True)
    assert {p.from_date for p in updated} == {date(2026, 12, 15)}
    assert goal_board(repository, 2027, TODAY).replans == 0
    with pytest.raises(RefusedChangeError):
        make_plans(repository, 2026, TODAY, update=True)


def test_forecast_splits_saving_and_investment(repo) -> None:
    from money_man.engine.forecast import forecast
    from money_man.services.cash_flow import saving_accounts
    from money_man.services.forecast import forecast_inputs

    repository, ids = repo
    inputs = forecast_inputs(repository, TODAY)
    assert inputs is not None
    result = forecast(inputs, repository.forecast_assumptions())
    saving_ids = saving_accounts(repository)
    assert saving_ids == {ids["cash"]}
    for i, month in enumerate(result.months[:24]):
        cash = result.monthly_audit[(month, ids["cash"])]
        # Saving: the cash account's change without its interest.
        assert result.saving(i, saving_ids) == cash.closing - cash.opening - cash.valuation
        assert result.saving(i, saving_ids) + result.investment(i, saving_ids) == result.saved(i)


def test_goals_on_the_shares_of_after_tax_income(repo) -> None:
    repository, _ = repo
    invest = repository.save_goal(yearly_goal("", "Freedom", "investment_rate", 2026, 1000))
    spend = repository.save_goal(yearly_goal("", "Living", "spending_rate", 2026, 9000))
    lines = {line.goal.id: line for line in goal_board(repository, 2026, TODAY).lines}
    # Each month: pension 400 + equity 300 + pillar 3a 600 of 6'700 after-tax income (19.4 %)
    # and rent 2'000 (29.9 %); February's bonus month is lower.
    assert lines[invest].months[0] == (Month(2026, 1), 1940)
    assert lines[spend].months[0] == (Month(2026, 1), 2985)
    # One month is left: ahead, not reached yet.
    assert lines[invest].status == "ahead" and lines[spend].status == "ahead"
    assert lines[invest].months_left == 1
    assert lines[spend].goal.reached(2985) and not lines[spend].goal.reached(9500)


def test_saving_is_checked_against_the_balance_sheets(repo) -> None:
    from money_man.services.cash_flow import cash_flow_view

    repository, ids = repo
    card = repository.create_account("Card", AccountSide.LIABILITY, "credit_card", "Cards")
    repository.set_balance(date(2026, 10, 31), ids["cash"], 7000_00)
    repository.set_balance(date(2026, 11, 30), card, 500_00)
    view = cash_flow_view(repository, M("2026-11"))
    year = view.year_check
    assert year is not None and (year.start, year.end) == (date(2025, 12, 31), date(2026, 11, 30))
    # Saving Jan-Nov: net pay 69'000 - rent 22'000 - pillar 3a 6'600; kept: cash +3'000 less
    # the card's 500.
    assert (year.saving_minor, year.kept_minor) == (40400_00, 2500_00)
    assert year.not_explained_minor == 37900_00
    month = view.month_check
    assert month is not None and month.start == date(2026, 10, 31)
    assert month.kept_minor == 1000_00 - 500_00
    # No balance sheet in the month before: no month check.
    assert cash_flow_view(repository, M("2026-10")).month_check is None


def test_a_month_without_its_payslip_is_incomplete(repo) -> None:
    import flet as ft

    from money_man.services.cash_flow import cash_flow_view
    from money_man.ui.cash_flow_view import summary_tile

    repository, _ = repo
    view = cash_flow_view(repository, M("2026-12"))  # payslips run to November
    assert view.incomplete and view.year_to == M("2026-11") and view.year_months == 11
    assert view.month_check is None and view.year_check is not None
    # The year column leaves December's costs out: the same as November's year to date.
    assert view.year_inputs == cash_flow_view(repository, M("2026-11")).year_inputs
    assert not cash_flow_view(repository, M("2026-11")).incomplete

    def texts(control) -> list[str]:
        found = [control.value] if isinstance(control, ft.Text) else []
        for name in ("content", "controls"):
            child = getattr(control, name, None)
            for item in child if isinstance(child, list) else [child]:
                if isinstance(item, ft.Control):
                    found += texts(item)
        return found

    # The summary flags the month and gives no month shares; the year's are there.
    shown = texts(summary_tile(view, "Jan to Nov 2026"))
    assert "incomplete: no payslip yet" in shown
    assert not any(t.startswith("2026-12 alone") for t in shown)
    assert sum(t.endswith("%") for t in shown) == 3
    november = cash_flow_view(repository, M("2026-11"))
    shown = texts(summary_tile(november, "2026 to date"))
    assert "incomplete: no payslip yet" not in shown
    assert any(t.startswith("2026-11 alone: spending") for t in shown)


def test_the_card_and_the_fixed_costs_fold_their_categories(repo) -> None:
    import flet as ft

    from money_man.services.cash_flow import cash_flow_view
    from money_man.ui.cash_flow_view import statement_table

    repository, _ = repo
    view = cash_flow_view(repository, M("2026-11"))
    redrawn: list[bool] = []
    rows = statement_table(
        view.month_statement, view.year_statement, "m", "y", refresh=lambda: redrawn.append(True)
    )
    folds = [
        (row, rows[i + 1])
        for i, row in enumerate(rows)
        if getattr(row, "tooltip", None) == "Show or hide the categories"
    ]
    assert folds  # the fixed costs, and the card when it has categories
    for head, inside in folds:
        assert isinstance(inside, ft.Column) and not inside.visible  # closed at first
        head.on_click(None)
        assert inside.visible
    assert len(redrawn) == len(folds)


def test_monthly_goal_details_name_each_month(repo) -> None:
    from dataclasses import replace

    from money_man.ui.goals_page import _monthly_details

    repository, _ = repo
    rate = repository.save_goal(yearly_goal("", "Rate", "saving_rate", 2026, 2000))
    line = next(x for x in goal_board(repository, 2026, TODAY).lines if x.goal.id == rate)
    shown = _monthly_details(replace(line, months=((Month(2026, 1), None), *line.months[1:])))
    assert shown[0].startswith("01 - · 02 ")


def test_a_goal_reads_in_three_lines_before_the_year(repo) -> None:
    from money_man.ui.goal_text import gap_text, three_lines

    repository, ids = repo
    save = repository.save_goal
    rate = save(yearly_goal("", "Rate", "investment_rate", 2027, 9900))
    house = save(yearly_goal("", "Fund", "invested", 2027, 900000_00, account_id=ids["fund"]))
    small = save(yearly_goal("", "3a", "invested", 2027, 6000_00, account_id=ids["p3"]))
    wealth = save(yearly_goal("", "NW", "net_worth_increase", 2027, 40000_00))
    make_plans(repository, 2027, TODAY)
    board = goal_board(repository, 2027, TODAY)
    lines = {x.goal.id: x for x in board.lines}
    assert "land at about +CHF " in three_lines(lines[wealth], board)[2]  # not a total
    # Nothing to judge yet: the status is the forecast's, never "On track" on 0 of 0.
    assert lines[house].status == "short" and lines[small].status == "on course"
    assert lines[rate].status == "short" and lines[rate].gap is not None
    assert gap_text(lines[rate].goal, -267) == "2.7 points"
    shown = three_lines(lines[house], board)
    assert shown[0] == "1. Now: the year starts on 1 January. Target: CHF 900'000."
    assert shown[1] == "2. To do: invest CHF 75'000 a month."
    assert shown[2].startswith("3. Forecast: with your recent spending, you should land at about")
    assert "invest 99 % of your estimated income, about CHF" in three_lines(lines[rate], board)[1]
    # The forecast covers little of the target: the plan is a straight line.
    plan = lines[house].plan
    assert plan is not None and plan.linear
    assert plan.expected_month_end(900000_00, Month(2027, 6)) == 450000_00


def test_a_goal_reads_in_three_lines_during_the_year(repo) -> None:
    from money_man.ui.goal_text import three_lines

    repository, _ = repo
    rate = repository.save_goal(yearly_goal("", "Rate", "investment_rate", 2026, 3000))
    cap = repository.save_goal(yearly_goal("", "Cap", "spending_cap", 2026, 1900_00))
    board = goal_board(repository, 2026, TODAY)
    lines = {x.goal.id: x for x in board.lines}
    line = lines[rate]
    assert line.started and line.status == "behind" and line.months_left == 1
    done = line.actual_change
    shown = three_lines(line, board)
    assert shown[0].startswith("1. Now: so far, you invested ") and "(expected: 30 %)" in shown[0]
    # What is missing falls on the last month: more than the target itself.
    assert line.needed is not None and line.needed > 3000 > done
    assert shown[1].startswith("2. To do: ")
    # 11 months at 2'000 (rent) of 12 x 1'900: 800 left for December.
    assert lines[cap].needed == 800_00
    assert three_lines(lines[cap], board)[1] == (
        "2. To do: until 31 December, spend at most CHF 800 a month."
    )


def test_the_year_over_is_read_on_its_last_day(repo) -> None:
    from money_man.ui.goal_text import three_lines

    repository, ids = repo
    nw = repository.save_goal(yearly_goal("", "NW", "net_worth_increase", 2026, 1000_00))
    before = goal_board(repository, 2026, TODAY).lines[0].actual_change
    repository.set_balance(date(2027, 1, 31), ids["cash"], 999999_00)  # the next year's money
    board = goal_board(repository, 2026, date(2027, 2, 5))
    line = next(x for x in board.lines if x.goal.id == nw)
    assert line.as_of == date(2026, 12, 31) and line.actual_change == before
    assert three_lines(line, board)[1] == "2. To do: nothing: the year is over."
