"""The Finance screen's budget (Phase 5d slice 3): hand-calculated cases, made-up data."""

from datetime import date
from pathlib import Path

import pytest

from money_man.data.database import Database
from money_man.data.repository import Repository
from money_man.data.statement_import import OUTFLOW, Statement, StatementRow
from money_man.engine.actions import over_budget_action
from money_man.engine.budget_plan import (
    ADJUSTABLE,
    BudgetLine,
    Leaves,
    default_budget,
    even_share,
)
from money_man.engine.fixed_costs import SPENDING
from money_man.models.account import AccountSide
from money_man.models.month import Month
from money_man.services.budget import (
    budget_view,
    budget_year,
    budget_years,
    save_amounts,
    total,
)

DECEMBER, MAY = date(2026, 12, 20), date(2027, 5, 10)


def line(budget: int, to_date: int, spent: int, **kw) -> BudgetLine:
    return BudgetLine("k", "Shopping", ADJUSTABLE, 0, budget, False, 3, to_date, spent, **kw)


def test_landing_and_left() -> None:
    # 1'200 a year, 300 to end March, 450 spent: 150 over, 750 left, landing 450 + 900.
    found = line(1200_00, 300_00, 450_00)
    assert (found.over_minor, found.left_minor, found.landing_minor) == (150_00, 750_00, 1350_00)


def test_over_needs_both_ten_percent_and_200() -> None:
    assert not line(1200_00, 300_00, 450_00).is_over  # +50 %, but only 150
    assert not line(12000_00, 3000_00, 3300_00).is_over  # 300, but exactly 10 %
    assert line(12000_00, 3000_00, 3300_01).is_over
    assert line(2400_00, 600_00, 800_00).is_over  # exactly 200
    assert not line(2400_00, 600_00, 900_00, watched=False).is_over


def test_defaults_and_even_spread() -> None:
    assert default_budget(1000_00, 0.015) == 1015_00
    assert default_budget(-50_00, 0.015) == 0  # a net refund is no budget
    assert even_share(1000_00, 1) == 83_33 and even_share(1000_00, 12) == 1000_00


def test_what_the_budget_leaves() -> None:
    found = Leaves(109_000_00, 76_000_00, 65_000_00)
    assert found.left_minor == 33_000_00 and found.markets_minor == 32_000_00
    assert Leaves(100_00, 20_00, 50_00).markets_minor == 0
    assert Leaves(100_00, 20_00, None).markets_minor is None


def test_the_action_names_what_is_left_a_month() -> None:
    # 2'400 a year, 900 spent after 3 months: 1'500 left over 9 months = 166.66.
    action = over_budget_action([line(2400_00, 600_00, 900_00)], 2027)
    assert action is not None and action.amount_minor == 300_00
    assert action.title == "Slow down or change the 2027 budget: Shopping +CHF 300.00"
    assert "end of March" in action.reason and "CHF 166.66 a month left" in action.reason
    used = over_budget_action([line(800_00, 200_00, 900_00)], 2027)
    assert used is not None and "the year's budget is used" in used.reason
    assert over_budget_action([], 2027) is None


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        card = repo.create_account("Card", AccountSide.LIABILITY, "credit_card", "X")
        repo.create_category("Shopping", "expense")
        repo.create_category("Other", "expense")
        ids = {c.name: c.id for c in repo.list_categories()}
        spend(repo, card, "2026.csv", [(date(2026, 3, 5), 1000_00, "SHOP")])
        spend(repo, card, "2025.csv", [(date(2025, 11, 5), 777_00, "SHOP")])  # before the base
        spend(repo, card, "x.csv", [(date(2026, 4, 5), 100_00, "UNKNOWN")])
        shop(repo, ids)
        repo.add_fixed_cost("Rent", SPENDING, "Housing", 500_00, "monthly", Month(2026, 1))
        repo.add_fixed_cost("Cover", SPENDING, "Other insurance", 90_00, "yearly", Month(2026, 4))
        repo.add_planned_flow(date(2027, 3, 31), "Course", 400_00, "outflow")
        repo.add_planned_flow(date(2027, 6, 30), "Course", 600_00, "outflow")
        repo.add_planned_flow(date(2027, 6, 30), "Tax bill 2026", 5000_00, "outflow")
        yield repo, card, ids


def spend(repo: Repository, card: str, name: str, rows, until: date | None = None) -> None:
    statement = Statement(name, "ubs_card", [StatementRow(d, a, OUTFLOW, t) for d, a, t in rows])
    if until:
        statement.covered = (rows[0][0], until)
    repo.commit_statement(card, statement)


def shop(repo: Repository, ids: dict[str, str]) -> None:
    for t in repo.list_transactions():
        if t.description == "SHOP":
            repo.set_category(t.id, ids["Shopping"])


def by_name(view) -> dict[str, BudgetLine]:
    return {x.name: x for x in view.lines}


def test_the_budget_is_decided_in_december(repo) -> None:
    repository, _, ids = repo
    assert budget_year(date(2026, 11, 30)) == 2026 and budget_year(DECEMBER) == 2027
    view = budget_view(repository, DECEMBER)
    assert view is not None and view.months_known == 0
    assert (view.base_first, view.base_last) == (Month(2025, 12), Month(2026, 11))
    lines = by_name(view)
    growth = 1 + view.inflation
    assert lines["Shopping"].budget_minor == round(1000_00 * growth)
    assert lines["Other"].budget_minor == round(100_00 * growth)  # the uncategorized joins it
    assert lines["Housing"].budget_minor == 6000_00 and lines["Course"].budget_minor == 1000_00
    assert lines["Other insurance"].budget_minor == 90_00
    assert "Tax bill 2026" not in lines
    save_amounts(repository, 2027, {ids["Shopping"]: 1200_00})
    typed = by_name(budget_view(repository, DECEMBER))["Shopping"]
    assert typed.typed and typed.budget_minor == 1200_00
    save_amounts(repository, 2027, {})
    assert not by_name(budget_view(repository, DECEMBER))["Shopping"].typed
    with pytest.raises(ValueError):
        save_amounts(repository, 2027, {ids["Shopping"]: -1})


def test_a_month_counts_once_its_card_statement_is_in(repo) -> None:
    repository, card, ids = repo
    save_amounts(repository, 2027, {ids["Shopping"]: 1200_00})
    spend(repository, card, "q1.csv", [(date(2027, 2, 3), 650_00, "SHOP")], date(2027, 4, 12))
    shop(repository, ids)
    view = budget_view(repository, MAY)
    # January to March are over and covered; April is over, its statement stops on the 12th.
    assert view is not None and view.months_known == 3
    assert view.waiting == ("2027-04 does not count yet: the Card statement stops on 2027-04-12")
    lines = by_name(view)
    shopping = lines["Shopping"]
    assert (shopping.to_date_minor, shopping.spent_minor) == (300_00, 650_00)
    assert shopping.landing_minor == 1550_00 and view.over == [shopping]
    assert lines["Course"].spent_minor == 400_00 and lines["Course"].landing_minor == 1000_00
    assert lines["Housing"].spent_minor == 1500_00 and lines["Other insurance"].spent_minor == 0
    everything = total(list(view.lines))
    assert everything.landing_minor - everything.budget_minor == sum(
        x.over_minor for x in view.lines
    )


def test_the_year_before_can_be_chosen_and_closes_on_what_was_spent(repo) -> None:
    repository, card, ids = repo
    save_amounts(repository, 2027, {ids["Shopping"]: 1200_00})
    spend(repository, card, "y.csv", [(date(2027, 2, 3), 650_00, "SHOP")], date(2028, 1, 9))
    shop(repository, ids)
    # The statements start on 5 November 2025: before the base of 2027 (December 2025), not
    # before the base of 2026 (December 2024).
    assert budget_years(repository, DECEMBER) == [2027]
    assert budget_years(repository, date(2027, 12, 5)) == [2027, 2028]
    assert budget_years(repository, date(2028, 3, 1)) == [2027, 2028]
    view = budget_view(repository, date(2028, 1, 20), 2027)
    assert view is not None and view.months_known == 12 and view.waiting is None
    shopping = by_name(view)["Shopping"]
    assert shopping.landing_minor == shopping.spent_minor == 650_00
    assert shopping.over_minor == -550_00


def test_no_budget_without_spending_before_the_year(tmp_path: Path) -> None:
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        assert budget_view(Repository(database), DECEMBER) is None
