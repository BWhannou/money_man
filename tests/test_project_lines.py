"""Bank lines linked to projects: each payment counted once. Made-up figures."""

from dataclasses import replace
from datetime import date
from pathlib import Path

import flet as ft
import pytest
from test_ui_headless import app, find, press, view, walk  # noqa: F401

from money_man.checklist import DONE, TODO, WAITING, month_checklist
from money_man.data.database import MIGRATIONS, Database
from money_man.data.errors import RefusedChangeError
from money_man.data.repository import Repository
from money_man.data.statement_import import INFLOW, OUTFLOW, Statement, StatementRow
from money_man.engine.projects import CARD, DECIDED, TRANSFER, instalments
from money_man.models.account import AccountSide
from money_man.models.month import Month
from money_man.services.budget import budget_view
from money_man.services.cash_projection import cash_projection
from money_man.services.projects import lines_for, project_views
from money_man.services.trips import trips_view

TODAY = date(2027, 5, 3)
DAY = date(2026, 3, 14)
ROWS = [
    StatementRow(date(2026, 6, 10), 90_00, OUTFLOW, "Book shop"),  # the 12 months before
    StatementRow(date(2027, 3, 14), 512_00, OUTFLOW, "Flying school"),
    StatementRow(date(2027, 3, 20), 300_00, OUTFLOW, "Headset shop"),
    StatementRow(date(2027, 3, 21), 40_00, OUTFLOW, "Book shop"),
    StatementRow(date(2027, 5, 2), 10_00, OUTFLOW, "Book shop"),
]


def _statement(rows=ROWS) -> Statement:
    period = (date(2026, 6, 1), date(2027, 5, 2))
    return Statement("card.csv", "swisscard", list(rows), covered=period)


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repository = Repository(database)
        bank = repository.create_account("Bank", AccountSide.ASSET, "cash", "X")
        card = repository.create_account("Card", AccountSide.LIABILITY, "credit_card", "X")
        repository.set_balance(date(2027, 3, 1), bank, 10_000_00)
        repository.commit_statement(card, _statement())
        leisure = repository.expense_category("Leisure")
        for t in repository.list_transactions():
            repository.set_category(t.id, leisure)
        project = repository.add_project("Licence")
        payments = instalments(date(2027, 3, 10), 500_00, 3)
        repository.save_project_payments(project, payments, TODAY)
        repository.set_project_status(project, DECIDED)
        yield repository


def _line(repo: Repository, text: str):
    return next(t for t in repo.list_transactions() if text in t.description)


def _budget(repo: Repository) -> dict[str, tuple[int, int]]:
    """Each line's budget and what was spent, January to April."""
    found = budget_view(repo, TODAY, 2027)
    assert found is not None and found.months_known == 4
    return {x.name: (x.budget_minor, x.spent_minor) for x in found.lines}


def test_a_card_payment_takes_the_place_of_the_planned_one(repo) -> None:
    project = repo.projects()[0].id
    march, april, may = repo.project_payments(project)
    # Before: 500 + 500 planned, and the card's 512 + 300 + 40.
    assert _budget(repo)["Licence"] == (1500_00, 1000_00)
    assert _budget(repo)["Leisure"][1] == 852_00

    repo.set_project(_line(repo, "Flying").id, project, march.id)
    assert _budget(repo)["Licence"] == (1500_00, 1012_00)  # 512 real, 500 of April
    assert _budget(repo)["Leisure"][1] == 340_00
    paid = repo.project_payments(project)[0]
    assert (paid.day, paid.paid, paid.method) == (date(2027, 3, 14), True, CARD)
    assert (paid.amount_minor, paid.cost_minor, paid.waiting) == (500_00, 512_00, False)

    # The headset was not planned: added to the cost, not to the budget.
    repo.set_project(_line(repo, "Headset").id, project)
    assert _budget(repo)["Licence"] == (1500_00, 1312_00)
    assert _budget(repo)["Leisure"][1] == 40_00
    (shown,) = project_views(repo, TODAY)
    assert (shown.planned_minor, shown.total_minor) == (1500_00, 1812_00)
    assert shown.paid_minor == 812_00 and shown.under_way and not shown.done

    # A transfer: the tick alone counts it, at its planned amount.
    repo.tick_payment(project, april.id, TRANSFER, TODAY)
    assert _budget(repo)["Licence"] == (1500_00, 1312_00)
    with pytest.raises(RefusedChangeError, match="in the future"):
        repo.tick_payment(project, may.id, CARD, TODAY)


def test_the_cash_projection_reads_the_card_bill_only(repo) -> None:
    project = repo.projects()[0].id
    bank = next(a.id for a in repo.list_accounts() if a.name == "Bank")

    def seen() -> tuple[int, int]:
        found = cash_projection(repo, bank, TODAY)
        assert found is not None
        planned = sum(-f.amount_minor for f in found.flows if "Licence" in f.label)
        return planned, found.card_average_minor

    # (0 + 852 + 0) / 3 for February to April; then without the project's 512.
    assert seen() == (1500_00, 284_00)
    repo.set_project(_line(repo, "Flying").id, project, repo.project_payments(project)[0].id)
    assert seen() == (1000_00, round(340_00 / 3))


def test_unlinking_puts_everything_back(repo) -> None:
    project = repo.projects()[0].id
    leisure = repo.expense_category("Leisure")
    repo.add_rule("description", "flying", leisure)
    before = _budget(repo)
    line, payment = _line(repo, "Flying").id, repo.project_payments(project)[0].id
    trip = repo.add_trip("Lakes", date(2027, 3, 1), date(2027, 3, 31), 200_00)
    for undo in (
        lambda: repo.set_project(line, None),
        lambda: repo.tick_payment(project, payment, None),
        lambda: repo.set_category(line, leisure),
    ):
        repo.set_project(line, project, payment)
        undo()
        found = _line(repo, "Flying")
        assert (found.project_id, found.payment_id, found.category_id) == (None, None, leisure)
        first = repo.project_payments(project)[0]
        assert (first.paid, first.method, first.line_id) == (False, "", None)
        assert _budget(repo) == before

    repo.set_project(line, project, payment)
    repo.set_trip(line, trip)  # to a trip instead
    assert not repo.project_payments(project)[0].paid
    repo.set_project(line, project, payment)
    assert _line(repo, "Flying").trip_id is None
    repo.set_excluded(line, True)
    assert not repo.project_payments(project)[0].paid and repo.project_lines() == []
    repo.set_excluded(line, False)

    # Its payment deleted, the line stays on the project; the project deleted, it goes back.
    repo.set_project(line, project, payment)
    repo.save_project_payments(project, repo.project_payments(project)[1:], TODAY)
    assert _line(repo, "Flying").project_id == project and not _line(repo, "Flying").payment_id
    repo.delete_project(project)
    assert _line(repo, "Flying").category_id == leisure and repo.planned_flows() == []


def test_what_cannot_be_linked(repo) -> None:
    project = repo.projects()[0].id
    first, second, _ = repo.project_payments(project)
    repo.set_project(_line(repo, "Flying").id, project, first.id)
    idea = repo.add_project("Idea")
    card = _line(repo, "Flying").account_id
    refund = Statement("b.csv", "swisscard", [StatementRow(TODAY, 5_00, INFLOW, "Refund")])
    repo.commit_statement(card, refund)
    repo.set_excluded(_line(repo, "Refund").id, False)
    headset = _line(repo, "Headset").id
    for wrong, why in (
        (lambda: repo.set_project(headset, project, first.id), "already has its bank line"),
        (lambda: repo.set_project(headset, project, "gone"), "no longer exists"),
        (lambda: repo.set_project(headset, idea), "decide it first"),
        (lambda: repo.set_project(_line(repo, "Refund").id, project, second.id), "received"),
    ):
        with pytest.raises(RefusedChangeError, match=why):
            wrong()
    repo.set_project(_line(repo, "Refund").id, project)  # it lowers the cost
    assert project_views(repo, TODAY)[0].extra_minor == -5_00


def test_the_two_checks(repo) -> None:
    project = repo.projects()[0].id
    first, second, _ = repo.project_payments(project)

    def step(key: str):
        steps = month_checklist(repo, Month(2027, 5), TODAY)
        return next((s for s in steps if s.key == key), None)

    assert step("project_lines") is None and step("categories").status == DONE
    repo.tick_payment(project, second.id, CARD, TODAY)  # 10 April: no line close to it
    assert repo.project_payments(project)[1].waiting
    repo.set_category(_line(repo, "Flying").id, None)
    found = step("categories")
    assert found.status == TODO and "1 line(s)" in found.detail and "2027-03" in found.detail
    # The school's line of 14 March is within a month of 10 April, and close to 500.
    assert [t.description for t in lines_for(repo, second)] == ["Flying school"]
    assert step("project_lines").status == TODO
    repo.set_project(_line(repo, "Flying").id, project, first.id)
    found = step("project_lines")
    assert found.status == WAITING and "CHF 500.00" in found.detail
    assert step("categories").status == DONE

    # The import undone, the payment waits for its line again.
    batch = repo.list_import_batches()[0]
    repo.delete_import_batch(batch.id)
    assert [p.waiting for p in repo.project_payments(project)] == [True, True, False]


def test_trips_to_come_and_travel_without_a_trip(repo) -> None:
    trip = repo.add_trip("Lakes", date(2027, 8, 1), date(2027, 8, 14), 250_00)
    done = repo.add_trip("Hills", date(2027, 3, 13), date(2027, 3, 15))
    travel = repo.expense_category("Travel")
    repo.set_trip(_line(repo, "Flying").id, done)
    repo.set_category(_line(repo, "Headset").id, travel)
    found = trips_view(repo, TODAY)
    assert [(v.trip.name, v.stage, v.spent_minor, v.left_minor) for v in found.trips] == [
        ("Lakes", "To come", 0, 250_00),
        ("Hills", "Done", 512_00, None),
    ]
    assert [t.description for t in found.alone] == ["Headset shop"]
    assert found.budgets == ((2027, 250_00, 0),)  # no Travel the year before: nothing budgeted
    repo.set_trip(_line(repo, "Headset").id, trip)  # paid before leaving
    assert trips_view(repo, TODAY).trips[0].left_minor == -50_00
    with pytest.raises(RefusedChangeError, match="above 0"):
        repo.update_trip(trip, "Lakes", date(2027, 8, 1), date(2027, 8, 14), 0)


def test_an_older_database_keeps_its_ticks(tmp_path: Path) -> None:
    with Database(tmp_path / "old.sqlite3") as database:
        database.migrate([m for m in MIGRATIONS if m[0] < "030"])
        database.connection.executescript(
            "INSERT INTO projects(id, name, kind, status) VALUES ('p', 'A', 'spending', 'decided');"
            "INSERT INTO planned_flows(id, flow_date, label, amount_minor, direction, plan_id, "
            "project_id, paid) VALUES ('x', '2026-05-31', 'A', 7000, 'outflow', 'p', 'p', 1);"
            "INSERT INTO trips(id, name, start_date, end_date) "
            "VALUES ('t', 'Lakes', '2026-06-01', '2026-06-14');"
        )
        assert database.migrate() == ["030_project_lines"]
        repo = Repository(database)
        (payment,) = repo.project_payments("p")
        assert payment.paid and not payment.waiting and payment.cost_minor == 70_00
        assert repo.list_trips()[0].budget_minor is None


def test_ticking_asks_how_it_was_paid(app) -> None:  # noqa: F811
    context, page, _ = app
    today = date.today()

    def fill(r) -> str:
        card = r.create_account("Test card", AccountSide.LIABILITY, "credit_card", "X")
        row = StatementRow(today, 510_00, OUTFLOW, "Flying school")
        r.commit_statement(card, Statement("c.csv", "swisscard", [row]))
        project = r.add_project("Licence")
        r.save_project_payments(project, instalments(today, 500_00, 1))
        r.set_project_status(project, DECIDED)
        r.add_trip("Lakes", date(today.year + 1, 8, 1), date(today.year + 1, 8, 9), 250_00)
        return project

    project = context.change(fill)
    context.state.extra["finance_tab"] = "Projects"
    context.show(view("Finance"))

    def texts() -> list[str]:
        return [str(t.value) for t in walk(context.body) if isinstance(t, ft.Text)]

    def tick() -> None:
        box = next(c for c in walk(context.body) if isinstance(c, ft.Checkbox))
        box.value = not box.value
        box.on_change(type("E", (), {"control": box})())

    assert "Lakes" in texts() and "Trips to come" in texts()
    tick()
    group = find_group(page.open_alert)
    radios = [c for c in walk(group.content) if isinstance(c, ft.Radio)]
    assert len(radios) == 3 and "Flying school" in radios[1].label
    group.value = CARD
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert "waiting for the card line" in " ".join(texts())
    # Its line chosen from the row, then unticked, then linked from Transactions.
    row = next(
        c
        for c in walk(context.body)
        if isinstance(c, ft.Container) and c.tooltip == "Choose its line"
    )
    row.on_click(None)
    group = find_group(page.open_alert)
    group.value = next(
        c.value for c in walk(group.content) if isinstance(c, ft.Radio) and "Flying" in str(c.label)
    )
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert context.read(lambda r: r.project_payments(project))[0].cost_minor == 510_00
    assert "Done" in texts()
    press(find(context.body, ft.TextButton, "Show all (1)"))
    tick()
    assert not context.read(lambda r: r.project_payments(project))[0].paid

    context.state.extra.update(tx_month="all", tx_account="all")
    context.show(view("Transactions"))
    fields = [
        c
        for c in walk(context.body)
        if isinstance(c, ft.Dropdown)
        and c.label == "Trip or project"
        and any("Licence:" in str(o.text) and "500.00" in str(o.text) for o in c.options)
    ]
    assert fields
    line = context.read(lambda r: _line(r, "Flying"))
    count = [t for t in context.read(lambda r: r.list_transactions()) if t.bucket != "transfer"]
    field = (
        fields[[t.id for t in count if not t.excluded].index(line.id)]
        if len(fields) > 1
        else fields[0]
    )
    field.value = next(o.key for o in field.options if "500.00" in str(o.text))
    field.on_select(type("E", (), {"control": field})())
    assert context.read(lambda r: r.project_payments(project))[0].line_minor == 510_00


def test_the_trips_open_on_their_lines(app) -> None:  # noqa: F811
    context, _, _ = app

    def fill(r) -> None:
        card = r.create_account("Test card", AccountSide.LIABILITY, "credit_card", "X")
        r.commit_statement(card, _statement([replace(x, transaction_date=DAY) for x in ROWS[1:3]]))
        r.set_trip(_line(r, "Flying").id, r.add_trip("Hills", DAY, DAY, 500_00))
        r.set_category(_line(r, "Headset").id, r.expense_category("Travel"))

    context.change(fill)
    context.state.extra["finance_tab"] = "Projects"
    context.show(view("Finance"))

    def texts() -> list[str]:
        return [str(t.value) for t in walk(context.body) if isinstance(t, ft.Text)]

    def opens() -> list[ft.Container]:
        return [
            c
            for c in walk(context.body)
            if isinstance(c, ft.Container) and c.tooltip == "Show or hide its lines"
        ]

    assert {"Trips made", "2026", "812", "512", "-12"} <= set(texts())
    assert "Flying school" not in texts() and len(opens()) == 2
    page_list = context.body.content
    opens()[0].on_click(None)
    assert context.body.content is page_list  # redrawn in place: it stays where it was scrolled
    opens()[1].on_click(None)
    assert {"Flying school", "Headset shop"} <= set(texts())
    # The one without a trip, linked from its own line.
    (field,) = [c for c in walk(context.body) if isinstance(c, ft.Dropdown)]
    field.value = next(o.key for o in field.options if o.text == "Hills")
    field.on_select(type("E", (), {"control": field})())
    assert "Travel without a trip" not in texts() and "-312" in texts()


def find_group(root) -> ft.RadioGroup:
    return next(c for c in walk(root) if isinstance(c, ft.RadioGroup))
