"""The Finance screen's Next franc section (Phase 5d slice 7), on made-up figures."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from money_man.data.database import Database
from money_man.data.repository import Repository
from money_man.engine.loan import LoanTerms
from money_man.engine.next_franc import LoanConditions, grow, repaid_early, repayment_penalty
from money_man.engine.real_estate import Holding, Loan
from money_man.engine.tax import TaxReturn, marginal_rate, saved_by
from money_man.models.account import AccountSide
from money_man.services.next_franc import (
    loan_conditions,
    next_franc_view,
    save_loan_conditions,
)
from money_man.services.tax import save_tax_return

TODAY = date(2026, 12, 22)
CONDITIONS = LoanConditions(Decimal(3000), Decimal("0.01"))


def test_the_penalty_and_the_months_gained() -> None:
    assert repayment_penalty(Decimal(3000), CONDITIONS) == 0
    assert repayment_penalty(Decimal(4000), CONDITIONS) == 40
    assert grow(1000_00, 0.10, 2) == 1210_00
    # Without interest: 1'200 at 100 a month is 12 months; 300 repaid is 3 fewer.
    assert repaid_early(Decimal(1200), Decimal(100), Decimal(0), Decimal(300)) == (3, 0)
    # At 1 % a month: 100 owed, 60 paid. 1.00 then 0.41 of interest; with 50 repaid, 0.50.
    months, saved = repaid_early(Decimal(100), Decimal(60), Decimal("0.01"), Decimal(50))
    assert months == 1 and saved == Decimal("0.91")
    with pytest.raises(ValueError):
        repaid_early(Decimal(1000), Decimal(1), Decimal("0.01"), Decimal(10))


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        yield Repository(database)


def test_the_uses_of_an_amount(repo) -> None:
    assert next_franc_view(repo, today=TODAY) is None
    ids = {
        name: repo.create_account(name, side, kind, "X")
        for name, side, kind in (
            ("Current", AccountSide.ASSET, "cash"),
            ("Small fund", AccountSide.ASSET, "investment"),
            ("Big fund", AccountSide.ASSET, "investment"),
            ("Pillar 2", AccountSide.ASSET, "retirement"),
            ("Pillar 3a", AccountSide.ASSET, "retirement"),
            ("Flat", AccountSide.ASSET, "real_estate"),
            ("Flat loan", AccountSide.LIABILITY, "loan"),
        )
    }
    for i, account in enumerate(ids.values()):
        repo.set_balance(date(2026, 12, 20), account, (i + 1) * 1000_00)
    view = next_franc_view(repo, today=TODAY)
    assert view is not None and view.loan is None and view.freedom_moves is None
    uses = {u.name: u for u in view.uses}
    assert list(uses) == ["Pillar 3a", "Pension fund buy-in", "Invest by the rule", "Keep as cash"]
    assert uses["Pillar 3a"].values_minor is None  # no return typed: the tax is not known
    assert uses["Invest by the rule"].detail.startswith("Big fund")
    low, middle, high = uses["Invest by the rule"].values_minor or (0, 0, 0)
    assert 0 < low < middle < high

    terms = LoanTerms(Decimal(12_000), Decimal(0), 120, 0, date(2026, 1, 1))
    repo.save_loan(Loan(ids["Flat loan"], "CHF", terms))
    repo.save_holding(
        Holding(
            ids["Flat"], "Flat", Decimal(10), Decimal(1000), "CHF", Decimal("0.1"),
            loan_account_id=ids["Flat loan"],
        )
    )  # fmt: skip
    last = TaxReturn(2025, 60_000_00, 60_000_00, 0, 10_000_00, 0.70, 0, 4000_00)
    save_tax_return(repo, last)
    save_loan_conditions(repo, ids["Flat loan"], CONDITIONS)
    assert loan_conditions(repo, ids["Flat loan"]) == CONDITIONS
    assert loan_conditions(repo, "other") is None

    view = next_franc_view(repo, 4000_00, TODAY)
    assert view is not None and view.loan is not None
    # 11 of 120 payments of 100 made: 10'900 owed, 9'000 if sold.
    assert view.loan.loan_status is not None and view.loan.loan_status.balance == 10_900
    assert view.loan.equity == -1900
    uses = {u.name: u for u in view.uses}
    assert uses["Repay the loan"].values_minor == (3960_00,) * 3  # 40 of penalty, no interest
    assert "penalty 40 at most" in uses["Repay the loan"].detail
    assert view.months_sooner == 40 and view.interest_saved == 0
    saved = saved_by(last, 2026, 4000_00)
    buy_in = uses["Pension fund buy-in"]
    assert buy_in.tax_saved_minor == saved
    assert buy_in.values_minor is not None and buy_in.values_minor[0] > 4000_00 + saved

    view = next_franc_view(repo, 50_00, TODAY)  # below the tables' step of CHF 100
    assert view is not None
    small = {u.name: u for u in view.uses}["Pillar 3a"].tax_saved_minor
    assert small == round(50_00 * marginal_rate(last, 2026))

    view = next_franc_view(repo, 20_000_00, TODAY)  # more than the rooms and the loan
    assert view is not None and view.repaid is None
    uses = {u.name: u for u in view.uses}
    for name in ("Repay the loan", "Pillar 3a", "Pension fund buy-in"):
        assert uses[name].values_minor is None
    assert uses["Pension fund buy-in"].tax_saved_minor == saved  # on the 4'000 that fit
    assert uses["Keep as cash"].values_minor is not None
