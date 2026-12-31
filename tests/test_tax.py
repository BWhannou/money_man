"""The Finance screen's tax (Phase 5d slice 6): the official tables' own rows, and made-up
returns and accounts."""

from datetime import date
from pathlib import Path

import pytest

from money_man.data.database import Database
from money_man.data.repository import Repository
from money_man.engine.actions import declare_action, pillar_3a_action
from money_man.engine.fixed_costs import SAVING
from money_man.engine.tax import (
    FEDERAL_INCOME,
    VAUD_INCOME,
    VAUD_WEALTH,
    TaxReturn,
    already_saved,
    base_tax,
    income_tax,
    marginal_rate,
    max_3a_minor,
    saved_by,
    wealth_tax,
)
from money_man.models.account import AccountSide
from money_man.models.month import Month
from money_man.services.actions import open_actions
from money_man.services.tax import save_tax_accounts, save_tax_return, tax_view

RETURN = TaxReturn(2025, 60_000_00, 60_000_00, 0, 10_000_00, 0.70, 0, 12_000_00)


@pytest.mark.parametrize(
    ("income", "centimes"),
    [(2_000, 2400), (5_900, 13500), (8_900, 26100), (294_200, 3543650), (300_000, 3633550)],
)
def test_vaud_income_table(income: int, centimes: int) -> None:
    assert base_tax(VAUD_INCOME, income) == centimes


@pytest.mark.parametrize(
    ("income", "centimes"),
    [
        (18_400, 0),
        (30_000, 11396),
        (33_100, 13783),
        (50_000, 40080),
        (70_000, 96840),
        (76_100, 114957),
        (79_000, 131882),
        (90_000, 202435),
        (108_800, 326515),
        (110_000, 336855),
        (125_000, 468855),
        (170_000, 927555),
        (300_000, 2610335),
    ],
)
def test_federal_table(income: int, centimes: int) -> None:
    assert base_tax(FEDERAL_INCOME, income) == pytest.approx(centimes, abs=5)


@pytest.mark.parametrize(
    ("wealth", "centimes"),
    [(49_999, 0), (60_000, 3265), (100_000, 7505), (130_000, 12575), (200_000, 26085)],
)
def test_wealth_table(wealth: int, centimes: int) -> None:
    assert base_tax(VAUD_WEALTH, wealth, 1000) == pytest.approx(centimes, abs=10)


def test_the_tax_of_a_year() -> None:
    # Vaud base at 60'000: 4'053 + 28 x 10 = 4'333; federal 671.40.
    assert income_tax(2026, 60_000_00, 60_000_00, 0.70) == pytest.approx(
        4333_00 * (1.55 * 0.95 + 0.70) + 671_40, abs=1
    )
    assert income_tax(2027, 60_000_00, 0, 0.70) == pytest.approx(
        4333_00 * (1.55 * 0.88 + 0.70), abs=1
    )
    assert wealth_tax(2026, 100_000_00, 0.70) == pytest.approx(75_05 * 2.25, abs=10)
    assert wealth_tax(2027, 100_000_00, 0.70) == pytest.approx(75_05 * 2.064, abs=10)


def test_what_a_deduction_saves() -> None:
    # All within one bracket: 10 % of Vaud's base and 2.97 % federal.
    rate = 0.10 * (1.55 * 0.95 + 0.70) + 0.0297
    assert marginal_rate(RETURN, 2026) == pytest.approx(rate, abs=1e-4)
    assert saved_by(RETURN, 2026, 1000_00) == pytest.approx(1000_00 * rate, abs=5)
    assert already_saved(RETURN, 2026, 5000_00) == pytest.approx(5000_00 * rate, abs=5)
    assert saved_by(RETURN, 2027, 1000_00) < saved_by(RETURN, 2026, 1000_00)
    assert max_3a_minor(2026) == max_3a_minor(2040) == 7258_00  # the last one known


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        yield Repository(database)


def test_the_accounts_to_declare_and_the_actions(repo) -> None:
    make = repo.create_account
    old = make("Current", AccountSide.ASSET, "cash", "X")
    fund = make("Fund", AccountSide.ASSET, "investment", "X")
    new = make("New bank", AccountSide.ASSET, "savings", "X")
    pension = make("Pillar 3a (Bank)", AccountSide.ASSET, "retirement", "X")
    card = make("Card", AccountSide.LIABILITY, "credit_card", "X")
    for account, amount in ((old, 100_00), (fund, 200_00), (card, 10_00)):
        repo.set_balance(date(2025, 12, 20), account, amount)
    for account, amount in (
        (old, 150_00),
        (fund, 90_000_00),
        (new, 50_00),
        (pension, 9000_00),
        (card, 20_00),
    ):
        repo.set_balance(date(2026, 12, 20), account, amount)
    start = Month(2026, 1)
    repo.add_fixed_cost(
        "3a", SAVING, None, 500_00, "monthly", start, day_of_month=28, target_account_id=pension
    )
    view = tax_view(repo)
    assert view is not None and view.last is None and view.savings == ()
    assert view.net_minor == 90_180_00 and view.retirement_minor == 9000_00
    assert view.paid_3a_minor == 6000_00 and view.room_3a_minor == 1258_00
    assert not view.missing  # nothing ticked yet

    save_tax_return(repo, RETURN)
    save_tax_accounts(repo, {old}, {old: "My statement"})
    view = tax_view(repo)
    assert view is not None and view.last == RETURN
    found = {a.name: (a.declared, a.new, a.group) for a in view.accounts}
    assert found == {
        "Current": (True, False, "In francs"),
        "Fund": (False, False, "In francs"),
        "New bank": (None, True, "In francs"),
        "Card": (False, False, "Debts"),
    }
    assert view.accounts[0].document == "My statement"
    # The 20'000 example is above the 12'000 that can be bought in.
    assert [s.paid_minor for s in view.savings] == [6000_00, 5000_00, 10_000_00]

    def keys(day: date) -> set[str]:
        return {a.key for a in open_actions(repo, day) if a.key.startswith("tax")}

    assert keys(date(2026, 12, 22)) == {"tax-3a"}
    assert keys(date(2027, 2, 1)) == {"tax-declare"}
    assert keys(date(2027, 5, 1)) == set()


def test_actions_stay_quiet() -> None:
    assert pillar_3a_action(58_00, None, date(2026, 12, 22)) is None  # too small
    assert pillar_3a_action(900_00, None, date(2026, 11, 30)) is None
    assert declare_action([], date(2027, 1, 5)) is None
