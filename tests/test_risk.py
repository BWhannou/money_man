"""The Finance screen's risks (Phase 5d slice 5): hand-calculated cases, made-up data."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from money_man.data.database import Database
from money_man.data.repository import Repository
from money_man.engine.actions import cash_limit_action, employer_limit_action
from money_man.engine.employer_risk import JobLoss, stress_cases
from money_man.engine.loan import LoanTerms
from money_man.engine.real_estate import Loan
from money_man.engine.risk import CurrencyLine, cover, risk_cases, worst_window
from money_man.models.account import AccountSide
from money_man.services.actions import open_actions
from money_man.services.risk import Limits, risk_limits, risk_view, save_risk_settings


def test_the_worst_twelve_months() -> None:
    series = {f"2008-{m:02d}": 100.0 for m in range(1, 13)}
    series |= {f"2009-{m:02d}": 60.0 if m == 2 else 90.0 for m in range(1, 13)}
    found = worst_window(series)
    assert found is not None and found[0] == "2009-02" and found[1] == pytest.approx(-0.4)
    assert worst_window({"2008-01": 1.0}) is None


def test_a_crash_everywhere_adds_the_other_stocks() -> None:
    # 1'000 of shares, 100 of matches, 50 of bonus; 5'000 of other stocks at -40 %.
    cases = stress_cases(1000_00, 100_00, 50_00, 0, JobLoss())
    found = risk_cases(cases, 5000_00, ("2008-12", -0.4))
    assert [c.name for c in found][1:3] == [
        "2008-like, UBS -70 %",
        "2008 everywhere, other stocks -40 %",
    ]
    alone, everywhere = found[1], found[2]
    assert alone.total_minor == -(700_00 + 70_00 + 50_00)
    assert everywhere.total_minor == alone.total_minor - 2000_00
    assert len(risk_cases(cases, 5000_00, None)) == 3  # no history: the employer's alone


def test_currency_and_cover() -> None:
    assert CurrencyLine("Loan", -500_00).fall_minor == 50_00  # owing it, a fall helps
    assert cover("Cash", 1000_00, 400_00).months == 2.5
    assert cover("Cash", 1000_00, None).months is None
    assert cover("Cash", -10_00, 400_00).months == 0


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        yield Repository(database)


def test_the_view_and_the_limits(repo) -> None:
    ids = {
        name: repo.create_account(name, side, kind, "X")
        for name, side, kind in (
            ("Current", AccountSide.ASSET, "cash"),
            ("Euro savings", AccountSide.ASSET, "savings"),
            ("Shares", AccountSide.ASSET, "employee_equity"),
            ("Fund", AccountSide.ASSET, "investment"),
            ("House loan", AccountSide.LIABILITY, "loan"),
            ("Card", AccountSide.LIABILITY, "credit_card"),
        )
    }
    amounts = (1000_00, 200_00, 300_00, 800_00, 500_00, 100_00)
    for account, amount in zip(ids.values(), amounts, strict=True):
        repo.set_balance(date(2026, 12, 20), account, amount)
    terms = LoanTerms(Decimal(1200), Decimal(0), 12, 0, date(2026, 1, 1), Decimal(0))
    repo.save_loan(Loan(ids["House loan"], "EUR", terms))
    view = risk_view(repo)
    assert view is not None and view.net_worth_minor == 1700_00
    assert view.cash_minor == 1100_00 and view.covers[1].amount_minor == 1900_00
    assert view.euro_net.amount_minor == -500_00
    assert view.limits == Limits() and view.over_share_minor == 0

    save_risk_settings(repo, Limits(employer_share=0.10), {ids["Euro savings"]})
    view = risk_view(repo)
    assert view is not None and view.euro_net.amount_minor == -300_00
    assert view.over_share_minor == 130_00  # 300 - 10 % of 1'700
    (action,) = [a for a in open_actions(repo) if a.key.startswith("risk")]
    assert action.title == "UBS shares are CHF 130.00 above your limit"
    save_risk_settings(repo, Limits(), set())
    assert risk_limits(repo) == Limits()
    assert not [a for a in open_actions(repo) if a.key.startswith("risk")]


def test_the_actions_need_a_limit_passed() -> None:
    assert employer_limit_action(0, 0.05, 0.10) is None
    assert cash_limit_action(0, 7, 6) is None
    action = cash_limit_action(500_00, 4.1, 6)
    assert action is not None and "cover 4.1 months" in action.reason
