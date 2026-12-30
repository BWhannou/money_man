"""Big projects (Phase 5d slice 8), on made-up figures."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import flet as ft
import pytest
from test_ui_headless import app, find, press, view, walk  # noqa: F401

from money_man.data.database import MIGRATIONS, Database
from money_man.data.repository import RefusedChangeError, Repository
from money_man.engine.projects import (
    CONSIDERING,
    DECIDED,
    DROPPED,
    HOME,
    HomePlan,
    Payment,
    home_effect,
    instalments,
    own_money,
    shift,
    spread,
)
from money_man.models.account import AccountSide
from money_man.services.projects import payments_to_confirm, project_views

TODAY = date(2027, 6, 15)
PLAN = HomePlan(600_000_00, 2030, 120_000_00, mortgage_rate=0.02, rent_minor=24_000_00)


def test_the_payments_changed_at_once() -> None:
    plan = instalments(date(2027, 1, 31), 100_00, 4, note="Lesson")
    assert [p.day.isoformat() for p in plan][1:3] == ["2027-02-28", "2027-03-31"]
    plan = [replace(p, id=str(i), paid=i == 0) for i, p in enumerate(plan)]
    moved = shift(plan, 2)
    assert moved[0] == plan[0] and moved[1].day == date(2027, 4, 28)
    assert spread(plan, 7)[-1].amount_minor == 300_00 - 6 * 42_85
    fewer = spread(plan, 2, 250_01)
    assert [(p.id, p.amount_minor) for p in fewer] == [("0", 100_00), ("1", 125_00), ("2", 125_01)]
    assert fewer[1].note == "Lesson"
    for wrong in (lambda: spread(plan[:1], 2), lambda: spread(plan, 0), lambda: spread(plan, 2, 1)):
        with pytest.raises(ValueError):
            wrong()
    assert Payment("", date(2027, 6, 14), 1).to_confirm(TODAY)
    assert not Payment("", TODAY, 1).to_confirm(TODAY)  # today is not late


def test_a_home_by_hand() -> None:
    assert PLAN.needed_minor == 150_000_00 and PLAN.mortgage_minor == 480_000_00
    assert PLAN.amortization_minor == round(80_000_00 / 15)
    # 24'000 of interest, 6'000 of upkeep, 5'333.33 paid down.
    assert PLAN.yearly_cost(0.05) == 35_333_33
    assert PLAN.test_share == pytest.approx(0.29444, abs=1e-4)
    largest = PLAN.largest_price_minor
    assert largest is not None
    assert replace(PLAN, price_minor=largest).test_share == pytest.approx(1 / 3, abs=1e-6)
    assert HomePlan.from_json(PLAN.to_json()) == PLAN
    assert replace(PLAN, income_minor=0).test_share is None

    # The pension fund brings 10 % of the price at most: 60'000 of its 90'000.
    accounts = [("a", "Fund", 50_000_00, 0.10, False), ("p", "Pension", 90_000_00, 0.0, True)]
    sources, missing = own_money(PLAN, accounts)
    assert [s.used_minor for s in sources] == [50_000_00, 60_000_00] and missing == 40_000_00
    sources, missing = own_money(PLAN, [("a", "Fund", 200_000_00, 0.10, False)])
    assert sources[0].used_minor == 150_000_00 and missing == 0
    # Two years on: 30'000 of costs, 21 % of 150'000 not earned, and each year the 24'000
    # of rent less 9'600 of interest and 6'000 of upkeep.
    assert home_effect(PLAN, sources, 2032) == -(30_000_00 + 31_500_00) + 2 * 8_400_00
    assert home_effect(PLAN, sources, 2029) == -30_000_00  # before the purchase: the costs
    assert home_effect(replace(PLAN, mortgage_rate=None), sources, 2032) is None


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        yield Repository(database)


def test_a_plan_becomes_a_project_and_nothing_moves(repo) -> None:
    plan = repo.add_planned_plan(date(2027, 5, 31), "Course", 100_00, "outflow", 3, 1, True)
    repo.add_planned_flow(date(2027, 8, 1), "Tax bill", 50_00, "outflow")
    refund = repo.add_planned_flow(date(2027, 8, 1), "Refund", 50_00, "inflow")

    def seen() -> list[tuple]:
        return [(f.flow_date, f.title, f.signed_minor, f.estimated) for f in repo.planned_flows()]

    before = seen()
    project = repo.project_from_plan(plan, TODAY)
    assert seen() == before
    assert [p.paid for p in repo.project_payments(project)] == [True, False, False]
    assert repo.project(project).status == DECIDED
    first = repo.project_payments(project)[0]
    for change in (
        lambda: repo.update_planned_flow(first.id, TODAY, 1_00),
        lambda: repo.delete_planned_flow(first.id),
        lambda: repo.delete_planned_plan(project),
        lambda: repo.set_plan_estimated(project, False),
        lambda: repo.project_from_plan(project),
        lambda: repo.project_from_plan(refund),
        lambda: repo.add_project("course"),
        lambda: repo.add_project(" "),
        lambda: repo.add_project("Home", HOME),
    ):
        with pytest.raises(RefusedChangeError):
            change()
    assert seen() == before


def test_the_status_says_what_counts(repo) -> None:
    project = repo.add_project("Trip", budget_minor=250_00)
    lines = instalments(date(2027, 5, 1), 100_00, 3)
    repo.save_project_payments(project, lines, TODAY)

    def counted() -> int:
        return sum(f.amount_minor for f in repo.planned_flows() if f.project_id == project)

    assert repo.project(project).status == CONSIDERING and counted() == 0
    assert len(repo.planned_flows(considered=project)) == 3
    assert payments_to_confirm(repo, TODAY) == []  # not decided: nothing to pay
    repo.set_project_status(project, DECIDED)
    assert counted() == 300_00
    assert [p.day for _, p in payments_to_confirm(repo, TODAY)] == [
        date(2027, 5, 1),
        date(2027, 6, 1),
    ]

    # The first one paid, for another amount; the second moved; the third dropped.
    a, b, _ = repo.project_payments(project)
    repo.save_project_payments(
        project,
        [replace(a, paid=True, amount_minor=120_00), replace(b, day=date(2027, 9, 1))],
        TODAY,
    )
    assert counted() == 220_00 and payments_to_confirm(repo, TODAY) == []
    ahead = [replace(p, paid=True) for p in repo.project_payments(project)]
    with pytest.raises(RefusedChangeError, match="in the future"):
        repo.save_project_payments(project, ahead, TODAY)
    with pytest.raises(RefusedChangeError, match="meanwhile"):
        repo.save_project_payments(project, [Payment("gone", TODAY, 1_00)], TODAY)
    assert counted() == 220_00

    repo.update_project(project, "Long trip", 200_00)
    assert {f.label for f in repo.planned_flows()} == {"Long trip"}
    repo.set_project_status(project, DROPPED)
    assert counted() == 120_00  # what was paid stays
    repo.delete_project(project)
    assert repo.projects() == [] and repo.planned_flows() == []


def test_what_a_project_changes(repo) -> None:
    cash = repo.create_account("Current", AccountSide.ASSET, "cash", "X")
    fund = repo.create_account("Fund", AccountSide.ASSET, "investment", "X")
    repo.set_balance(date(2027, 6, 1), cash, 10_000_00)
    repo.set_balance(date(2027, 6, 1), fund, 200_000_00)
    trip = repo.add_project("Trip")
    repo.save_project_payments(trip, instalments(date(2027, 9, 1), 1000_00, 2), TODAY)
    home = repo.add_project("Home", HOME, home=replace(PLAN, accounts=(fund,)))
    with pytest.raises(RefusedChangeError, match="only be considered"):
        repo.set_project_status(home, DECIDED)

    views = {v.project.name: v for v in project_views(repo, TODAY)}
    effect = views["Trip"].spending
    assert effect is not None and effect.lowest_cash == (10_000_00, 8_000_00)
    assert effect.net_worth is not None and effect.net_worth[0] - effect.net_worth[1] >= 2000_00
    repo.set_project_status(trip, DECIDED)  # the same comparison once it is decided
    decided = next(v for v in project_views(repo, TODAY) if v.project.id == trip)
    assert decided.spending == effect

    bought = views["Home"].home
    assert bought is not None and bought.missing_minor == 0 and bought.net_worth is not None
    assert bought.sources[0].used_minor == 150_000_00
    assert bought.monthly == (2000_00, round((9_600_00 + 6_000_00 + 5_333_33) / 12))
    assert bought.freedom is None  # no birth date


def test_an_older_database_keeps_its_planned_payments(tmp_path: Path) -> None:
    with Database(tmp_path / "old.sqlite3") as database:
        database.migrate([m for m in MIGRATIONS if m[0] < "028"])
        database.connection.execute(
            "INSERT INTO planned_flows(id, flow_date, label, amount_minor, direction, plan_id) "
            "VALUES ('x', '2027-05-31', 'Tax bill', 320000, 'outflow', 'x')"
        )
        database.connection.commit()
        assert database.migrate()[0] == "028_projects"
        (flow,) = Repository(database).planned_flows()
    assert (flow.label, flow.amount_minor, flow.project_id) == ("Tax bill", 3200_00, None)


def test_the_projects_tab(app) -> None:  # noqa: F811
    from money_man.checklist import month_checklist
    from money_man.models.month import Month

    context, page, ids = app
    year = date.today().year

    def texts() -> list[str]:
        return [str(t.value) for t in walk(context.body) if isinstance(t, ft.Text)]

    def menu(label: str) -> None:
        items = [c for c in walk(context.body) if isinstance(c, ft.PopupMenuButton)]
        next(i for m in items for i in m.items if i.content == label).on_click(None)

    def write(form, **fields: str) -> None:
        for label, value in fields.items():
            find(form, ft.TextField, label).value = value

    # A plan of the Cash projection, moved from its menu; there it is only shown.
    context.change(
        lambda r: r.add_planned_plan(date(year + 1, 3, 31), "Course", 100_00, "outflow", 4)
    )
    context.show(view("Cash projection"))
    menu("Make it a project")
    assert "from Projects" in texts()
    menu("Open the project")
    assert "Course" in texts() and "Decided" in texts() and "CHF 400" in texts()

    # Three payments left out of four shown; all of them, then what is left spread over 8.
    ticks = [c for c in walk(context.body) if isinstance(c, ft.Checkbox)]
    assert len(ticks) == 3
    press(find(context.body, ft.TextButton, "Show all (4)"))
    press(find(context.body, ft.TextButton, "Change the ones left"))
    form = page.open_alert
    write(form, **{"Spread over (number of payments)": "8"})
    press(find(form, ft.FilledButton, "Save"))
    lines = context.read(lambda r: r.project_payments(r.projects()[0].id))
    assert [p.amount_minor for p in lines] == [50_00] * 8

    # A payment of the past: to confirm on the tab and in the checklist, until it is ticked.
    press(find(context.body, ft.TextButton, "Add payments"))
    form = page.open_alert
    write(form, **{"First date (YYYY-MM-DD)": "2026-01-15", "Amount each time (CHF)": "70"})
    press(find(form, ft.FilledButton, "Save"))
    assert "to confirm: paid?" in texts()

    def step():
        steps = context.read(lambda r: month_checklist(r, Month(2026, 12)))
        return next((s for s in steps if s.key == "projects"), None)

    found = step()
    assert found is not None and found.tab == "Projects"
    box = next(c for c in walk(context.body) if isinstance(c, ft.Checkbox))
    box.value = True
    box.on_change(type("E", (), {"control": box})())
    assert step() is not None  # asked first how it was paid
    next(c for c in walk(page.open_alert) if isinstance(c, ft.RadioGroup)).value = "transfer"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert step() is None and "to confirm: paid?" not in texts()
    # One still to come cannot be ticked.
    box = [c for c in walk(context.body) if isinstance(c, ft.Checkbox)][-1]
    box.value = True
    box.on_change(type("E", (), {"control": box})())
    assert "in the future" in page.last_message

    # A project being considered counts nowhere.
    counted = len(context.read(lambda r: r.planned_flows()))
    press(find(context.body, ft.OutlinedButton, "Add a project"))
    form = page.open_alert
    write(
        form,
        **{
            "Name (a course, a car, a long trip)": "Car",
            "First payment (YYYY-MM-DD)": f"{year + 1}-05-01",
            "Amount each time (CHF)": "1'000",
        },
    )
    press(find(form, ft.FilledButton, "Save"))
    assert "Being considered" in texts() and "Effect, Baseline" in texts()
    assert len(context.read(lambda r: r.planned_flows())) == counted

    press(find(context.body, ft.OutlinedButton, "Home purchase"))
    form = page.open_alert
    write(form, **{"Price, CHF": "20'000", "Gross income a year": "9'000"})
    find(form, ft.Checkbox, "Fund").value = True
    press(find(form, ft.FilledButton, "Save"))
    assert "Own money, today's balances" in texts() and "Banks' test" in texts()
    home = context.read(lambda r: next(p for p in r.projects() if p.home))
    assert home.home.accounts == (ids["fund"],)

    context.show(view("Finance"))
    context.state.extra["finance_tab"] = "Summary"
    context.render()
    assert "CHF 400 left to pay" in texts()
