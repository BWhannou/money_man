"""Fixed costs outside the credit card and income tax under ordinary taxation (invented)."""

from pathlib import Path

import flet as ft
import pytest
from test_ui_headless import app, find, press, view, walk  # noqa: F401  (app is a fixture)

from money_man.data.database import Database
from money_man.data.repository import RefusedChangeError, Repository
from money_man.engine.cash_flow_statement import PeriodInputs, add, statement
from money_man.engine.fixed_costs import FixedCost
from money_man.services import month_inputs


def test_a_cost_falls_due_by_its_frequency() -> None:
    rent = FixedCost("a", "Rent", "spending", 2000_00, "monthly", "2026-03", "2026-05")
    assert [rent.due(m) for m in ("2026-02", "2026-03", "2026-05", "2026-06")] == [
        False,
        True,
        True,
        False,
    ]
    insurance = FixedCost("b", "Insurance", "spending", 600_00, "quarterly", "2025-11")
    assert [
        m for m in ("2025-11", "2025-12", "2026-01", "2026-02", "2026-05") if insurance.due(m)
    ] == [
        "2025-11",
        "2026-02",
        "2026-05",
    ]
    tax = FixedCost("c", "Tax bill", "tax", 12000_00, "yearly", "2026-04")
    assert tax.due("2027-04") and not tax.due("2026-10") and tax.monthly_minor == 1000_00


def test_statement_with_fixed_costs_and_ordinary_tax() -> None:
    month = PeriodInputs(
        payslip_count=1,
        gross_minor=10000_00,
        social_excl_pension_minor=700_00,
        pension_minor=600_00,
        equity_minor=700_00,
        net_pay_minor=8000_00,
        spending=(("Uncategorized", 1500_00),),
        fixed=(("Rent", 2000_00), ("Phone", 80_00)),
        ordinary_tax_minor=1500_00,
    )
    s = statement(month)
    assert s.after_tax_income_minor == 8000_00 - 1500_00 + 600_00 + 700_00
    assert s.spending_minor == 2080_00 + 1500_00
    assert s.saved_minor == 7800_00 - 3580_00
    assert s.left_in_cash_minor == 8000_00 - 1500_00 - 3580_00
    lines = {line.label: line.amount_minor for line in s.lines}
    assert lines["Rent (fixed)"] == -2000_00 and lines["Fixed costs"] == -2080_00
    assert lines["Credit card"] == -1500_00
    assert lines["Income tax (ordinary taxation)"] == -1500_00
    saved = [line.amount_minor for line in s.lines if line.section == "saved" and not line.total]
    assert sum(saved) == s.saved_minor
    year = add([month, month])
    assert dict(year.fixed) == {"Rent": 4000_00, "Phone": 160_00}
    assert year.ordinary_tax_minor == 3000_00


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        yield Repository(database)


def test_fixed_costs_are_stored_changed_and_ended(repo: Repository) -> None:
    rent = repo.add_fixed_cost("Rent", "spending", 2000_00, "monthly", "2026-01")
    repo.add_fixed_cost("Tax instalment", "tax", 1200_00, "monthly", "2026-10")
    newer = repo.change_fixed_cost(rent, "2026-07", 2100_00)
    assert [(c.amount_minor, c.start_month, c.end_month) for c in repo.fixed_costs()][:2] == [
        (2000_00, "2026-01", "2026-06"),
        (2100_00, "2026-07", None),
    ]
    assert month_inputs(repo, "2026-06").fixed == (("Rent", 2000_00),)
    november = month_inputs(repo, "2026-11")
    assert november.fixed == (("Rent", 2100_00),) and november.ordinary_tax_minor == 1200_00

    repo.end_fixed_cost(newer, "2026-12")
    assert month_inputs(repo, "2027-01").fixed == ()
    with pytest.raises(RefusedChangeError, match="delete it"):
        repo.end_fixed_cost(newer, "2026-05")
    with pytest.raises(RefusedChangeError, match="not a month"):
        repo.add_fixed_cost("Phone", "spending", 80_00, "monthly", "2026-13")
    with pytest.raises(RefusedChangeError, match="positive"):
        repo.add_fixed_cost("Phone", "spending", 0, "monthly", "2026-01")
    repo.delete_fixed_cost(newer)
    assert len(repo.fixed_costs()) == 2


def test_fixed_costs_on_the_budget_screen(app) -> None:
    context, page, _ = app
    context.state.extra["month"] = "2026-06"
    context.show(view("Budget"))
    press(find(context.body.content, ft.OutlinedButton, "Add fixed cost"))
    find(page.open_alert, ft.TextField, "Name (e.g. Rent, Phone and internet)").value = "Rent"
    find(page.open_alert, ft.TextField, "Amount each time (CHF)").value = "2'000"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "Rent added."
    texts = [str(c.value) for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "Rent (fixed)" in [t.strip() for t in texts]
    assert texts.count("CHF -2'000.00") >= 2  # the month and the year to date

    press(find(context.body.content, ft.TextButton, "New amount"))
    find(page.open_alert, ft.TextField, "New amount (CHF)").value = "2100"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "Rent: new amount from 2026-06."
    rows = context.read(lambda r: r.fixed_costs())
    assert [(c.amount_minor, c.start_month) for c in rows] == [(2100_00, "2026-06")]
