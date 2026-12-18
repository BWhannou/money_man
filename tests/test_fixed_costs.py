"""Fixed costs outside the credit card and income tax under ordinary taxation (invented)."""

from datetime import date
from pathlib import Path

import flet as ft
import pytest
from test_ui_headless import app, find, press, view, walk  # noqa: F401

from money_man.data.database import Database
from money_man.data.repository import RefusedChangeError, Repository
from money_man.engine.cash_flow_statement import PeriodInputs, add, statement
from money_man.engine.fixed_costs import FixedCost
from money_man.models.month import Month
from money_man.services.cash_flow import month_inputs

M = Month.parse


def test_a_cost_falls_due_by_its_frequency() -> None:
    rent = FixedCost(
        "a", "Rent", "spending", "Housing", 2000_00, "monthly", M("2026-03"), M("2026-05")
    )
    assert [rent.due(M(m)) for m in ("2026-02", "2026-03", "2026-05", "2026-06")] == [
        False,
        True,
        True,
        False,
    ]
    insurance = FixedCost(
        "b", "Insurance", "spending", "Other insurance", 600_00, "quarterly", M("2025-11")
    )
    assert [
        m for m in ("2025-11", "2025-12", "2026-01", "2026-02", "2026-05") if insurance.due(M(m))
    ] == [
        "2025-11",
        "2026-02",
        "2026-05",
    ]
    tax = FixedCost("c", "Tax bill", "tax", None, 12000_00, "yearly", M("2026-04"))
    assert tax.due(M("2027-04")) and not tax.due(M("2026-10")) and tax.monthly_minor == 1000_00


def test_statement_with_fixed_costs_and_ordinary_tax() -> None:
    month = PeriodInputs(
        payslip_count=1,
        gross_minor=10000_00,
        social_excl_pension_minor=700_00,
        pension_minor=600_00,
        equity_minor=700_00,
        net_pay_minor=8000_00,
        spending=(("Uncategorized", 1500_00),),
        fixed=(("Housing", 2000_00), ("Telecom", 80_00)),
        ordinary_tax_minor=1500_00,
        fixed_investing_minor=600_00,
    )
    s = statement(month)
    assert s.after_tax_income_minor == 8000_00 - 1500_00 + 600_00 + 700_00
    assert s.spending_minor == 2080_00 + 1500_00
    assert s.investment_minor == 600_00 + 700_00 + 600_00
    assert s.saving_minor == 8000_00 - 1500_00 - 3580_00 - 600_00
    lines = {line.label: line.amount_minor for line in s.lines}
    assert lines["Housing"] == 2000_00 and lines["Fixed costs"] == 2080_00
    assert lines["Pillar 3a and other standing orders"] == 600_00
    assert lines["Credit card"] == 1500_00
    assert lines["Income tax (ordinary taxation)"] == -1500_00
    saved = [line.amount_minor for line in s.lines if line.section == "saving" and not line.total]
    assert sum(saved) == s.saving_minor
    year = add([month, month])
    assert dict(year.fixed) == {"Housing": 4000_00, "Telecom": 160_00}
    assert (year.ordinary_tax_minor, year.fixed_investing_minor) == (3000_00, 1200_00)


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        yield Repository(database)


def test_fixed_costs_are_stored_changed_and_ended(repo: Repository) -> None:
    rent = repo.add_fixed_cost("Rent", "spending", "Housing", 2000_00, "monthly", "2026-01")
    repo.add_fixed_cost("Charges", "spending", "Housing", 250_00, "monthly", "2026-01")
    repo.add_fixed_cost("Health", "spending", "Health insurance", 450_00, "monthly", "2026-01")
    repo.add_fixed_cost("Tax instalment", "tax", "Housing", 1200_00, "monthly", "2026-10")
    repo.add_fixed_cost("Pillar 3a", "saving", None, 7258_00, "yearly", "2026-12")
    newer = repo.change_fixed_cost(rent, "2026-07", 2100_00)
    rents = [c for c in repo.fixed_costs() if c.name == "Rent"]
    assert [(c.amount_minor, c.start_month, c.end_month) for c in rents] == [
        (2000_00, M("2026-01"), M("2026-06")),
        (2100_00, M("2026-07"), None),
    ]
    assert dict(month_inputs(repo, M("2026-06")).fixed) == {
        "Housing": 2250_00,  # rent and charges, one line
        "Health insurance": 450_00,
    }
    november = month_inputs(repo, M("2026-11"))
    assert dict(november.fixed)["Housing"] == 2350_00 and november.ordinary_tax_minor == 1200_00
    assert november.fixed_investing_minor == 0
    december = month_inputs(repo, M("2026-12"))  # no account given: investment
    assert (december.fixed_investing_minor, december.fixed_saving_minor) == (7258_00, 0)
    assert [c.category for c in repo.fixed_costs() if c.kind != "spending"] == [None, None]

    repo.end_fixed_cost(newer, "2026-12")
    assert dict(month_inputs(repo, M("2027-01")).fixed)["Housing"] == 250_00
    with pytest.raises(RefusedChangeError, match="delete it"):
        repo.end_fixed_cost(newer, "2026-05")
    with pytest.raises(RefusedChangeError, match="not a month"):
        repo.add_fixed_cost("Phone", "spending", "Telecom", 80_00, "monthly", "2026-13")
    with pytest.raises(RefusedChangeError, match="positive"):
        repo.add_fixed_cost("Phone", "spending", "Telecom", 0, "monthly", "2026-01")
    with pytest.raises(RefusedChangeError, match="category"):
        repo.add_fixed_cost("Phone", "spending", None, 80_00, "monthly", "2026-01")
    repo.delete_fixed_cost(newer)
    assert len(repo.fixed_costs()) == 5


def test_the_first_month_can_be_moved(repo: Repository) -> None:
    pillar = repo.add_fixed_cost("Pillar 3a", "saving", None, 400_00, "monthly", "2027-01")
    repo.set_fixed_cost_start(pillar, "2026-12")
    [cost] = repo.fixed_costs()
    assert cost.start_month == M("2026-12") and cost.due(M("2026-12"))
    with pytest.raises(RefusedChangeError, match="not a month"):
        repo.set_fixed_cost_start(pillar, "2026-13")

    # After a new amount, the later line cannot start inside the earlier one.
    later = repo.change_fixed_cost(pillar, "2027-06", 500_00)
    with pytest.raises(RefusedChangeError, match="runs until 2027-05"):
        repo.set_fixed_cost_start(later, "2027-04")
    repo.set_fixed_cost_start(later, "2027-07")  # a gap is allowed
    repo.end_fixed_cost(later, "2027-12")
    with pytest.raises(RefusedChangeError, match="ends in 2027-12"):
        repo.set_fixed_cost_start(later, "2028-01")


def test_fixed_costs_on_the_budget_screen(app) -> None:  # noqa: F811
    context, page, _ = app
    month = date.today().isoformat()[:7]  # no data yet: the screen shows this month
    context.show(view("Cash flow"))
    press(find(context.body.content, ft.OutlinedButton, "Add fixed cost"))
    find(page.open_alert, ft.TextField, "Name (e.g. Rent, Basic health insurance)").value = "Rent"
    find(page.open_alert, ft.TextField, "Amount each time (CHF)").value = "2'000"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "Rent added."
    texts = [str(c.value) for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "Housing" in [t.strip() for t in texts]  # the category, in the statement
    assert texts.count("-CHF 2'000.00") >= 2  # the month and the year to date

    menu = next(
        c
        for c in walk(context.body.content)
        if isinstance(c, ft.PopupMenuButton) and c.tooltip == "Change"
    )
    press(next(item for item in menu.items if item.content == "New amount"))
    find(page.open_alert, ft.TextField, "New amount (CHF)").value = "2100"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == f"Rent: new amount from {month}."
    rows = context.read(lambda r: r.fixed_costs())
    assert [(c.amount_minor, c.start_month) for c in rows] == [(2100_00, M(month))]

    menu = next(
        c
        for c in walk(context.body.content)
        if isinstance(c, ft.PopupMenuButton) and c.tooltip == "Change"
    )
    press(next(item for item in menu.items if item.content == "First month"))
    find(page.open_alert, ft.TextField, "First month paid (YYYY-MM)").value = "2026-01"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "Rent starts in 2026-01."
    assert [c.start_month for c in context.read(lambda r: r.fixed_costs())] == [M("2026-01")]


def test_costs_not_running_are_folded_away(app) -> None:  # noqa: F811
    context, _, _ = app
    context.change(
        lambda r: (
            r.add_fixed_cost("Old gym", "spending", "Other insurance", 80_00, "monthly", "2020-01")
            and r.end_fixed_cost(
                next(c.id for c in r.fixed_costs() if c.name == "Old gym"), "2020-12"
            )
        ),
        "",
    )
    context.change(
        lambda r: r.add_fixed_cost("Rent", "spending", "Housing", 2000_00, "monthly", "2020-01"),
        "",
    )
    context.change(
        lambda r: r.add_fixed_cost(
            "New gym", "spending", "Other insurance", 90_00, "monthly", "2099-01"
        ),
        "",
    )
    context.show(view("Cash flow"))

    def shown(name: str) -> bool:
        def visible(c: ft.Control, parents: list[ft.Control]) -> bool:
            return all(getattr(p, "visible", True) is not False for p in [*parents, c])

        found = []

        def go(c: ft.Control, parents: list[ft.Control]) -> None:
            if isinstance(c, ft.Text) and c.value == name:
                found.append(visible(c, parents))
            for attr in ("content", "controls"):
                child = getattr(c, attr, None)
                for item in child if isinstance(child, list) else [child]:
                    if isinstance(item, ft.Control):
                        go(item, [*parents, c])

        go(context.body.content, [])
        return any(found)

    assert shown("Rent") and not shown("Old gym") and not shown("New gym")
    for about, name in (("Costs that ended", "Old gym"), ("Costs starting after", "New gym")):
        head = next(
            c
            for c in walk(context.body.content)
            if isinstance(c, ft.Container) and str(c.tooltip or "").startswith(about)
        )
        head.on_click(None)
        assert shown(name)


def test_costs_entered_before_categories_get_one_from_their_name(tmp_path: Path) -> None:
    from money_man.data.database import MIGRATIONS

    with Database(tmp_path / "old.sqlite3") as database:
        database.migrate([m for m in MIGRATIONS if m[0] < "015"])
        rows = [
            ("Rent", "spending"),
            ("Health care", "spending"),
            ("Moto Insurance", "spending"),
            ("Mobile phone", "spending"),
            ("Home wifi", "spending"),
            ("Streaming", "spending"),
            ("Tax instalment", "tax"),
        ]
        for i, (name, kind) in enumerate(rows):
            database.connection.execute(
                "INSERT INTO fixed_costs(id, name, kind, amount_minor, frequency, start_month) "
                "VALUES (?, ?, ?, 100, 'monthly', '2026-01')",
                (str(i), name, kind),
            )
        database.connection.commit()
        assert database.migrate()[0] == "015_fixed_cost_categories"
        found = {c.name: c.category for c in Repository(database).fixed_costs()}
    assert found == {
        "Rent": "Housing",
        "Health care": "Health insurance",
        "Moto Insurance": "Moto insurance",
        "Mobile phone": "Telecom",
        "Home wifi": "Telecom",
        "Streaming": "Subscriptions",
        "Tax instalment": None,
    }


def test_transactions_offer_the_default_categories(app) -> None:  # noqa: F811
    from test_statement_import import SWISSCARD

    from money_man.data.statement_import import parse_statement_text
    from money_man.models.account import AccountSide

    context, page, _ = app
    card = context.read(
        lambda r: r.create_account("SC card", AccountSide.LIABILITY, "credit_card", "Cards")
    )
    context.change(lambda r: r.commit_statement(card, parse_statement_text(SWISSCARD)))
    context.show(view("Transactions"))
    press(find(context.body.content, ft.FilledButton, "Set up the default categories"))
    press(find(page.open_alert, ft.FilledButton, "Set up"))
    assert page.last_message.startswith("10 categories created")
    assert len(context.read(lambda r: r.list_categories())) == 10
