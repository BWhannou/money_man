"""Real estate: the loan schedule with a deferral, the holding valuation, storage, the workbook
reader, and the summary with its balance-sheet check. All figures are invented."""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from money_man.data.database import Database
from money_man.data.real_estate_import import parse_real_estate
from money_man.data.repository import RefusedChangeError, Repository
from money_man.engine.loan import LoanTerms, add_months, annuity, schedule, status, yearly
from money_man.engine.real_estate import Holding, Loan, operation
from money_man.models.account import AccountSide
from money_man.services.real_estate import real_estate_summary

TERMS = LoanTerms(
    principal=Decimal(100_000),
    annual_rate=Decimal("0.03"),
    term_months=120,
    deferral_months=6,
    start_date=date(2020, 1, 31),
    monthly_insurance=Decimal("10"),
)


def test_schedule_sets_the_deferral_interest_aside_then_amortizes() -> None:
    rows = schedule(TERMS)
    assert all(r.payment == 0 and r.deferred and r.interest == 250 for r in rows[:6])
    assert rows[5].closing == 101_500  # 6 x 250, without interest on the interest
    payment = rows[6].payment
    assert all(abs(r.payment - payment) < Decimal("1e-9") for r in rows[6:])  # the last one too
    # The interest set aside is repaid first: the capital, and its interest, do not move yet.
    assert [r.interest for r in rows[6:8]] == [250, 250]
    assert rows[6].closing == 101_500 - (payment - 250)
    assert rows[8].interest < 250  # 1500 is cleared in the second month
    # By hand: the capital left after 2 months is an ordinary loan over the other 112.
    left = 100_000 - (2 * (payment - 250) - 1500)
    assert abs(payment - annuity(left, Decimal("0.0025"), 112)) < Decimal("1e-9")
    assert rows[-1].closing == 0 and len(rows) == 120
    assert all(r.insurance == 10 for r in rows)
    assert rows[1].due_date == date(2020, 2, 29)  # EDATE clips to the month's end
    assert add_months(date(2021, 1, 31), 13) == date(2022, 2, 28)


def test_schedule_without_a_deferral_or_a_rate() -> None:
    plain = LoanTerms(Decimal(1000), Decimal("0.12"), 12, 0, date(2020, 1, 1))
    assert abs(schedule(plain)[0].payment - annuity(Decimal(1000), Decimal("0.01"), 12)) < 1
    assert schedule(plain)[0].interest == 10 and schedule(plain)[-1].closing == 0
    free = LoanTerms(Decimal(1000), Decimal(0), 12, 2, date(2020, 1, 1))
    assert schedule(free)[2].payment == 100 and schedule(free)[-1].closing == 0


def test_status_on_a_day() -> None:
    rows = schedule(TERMS)
    s = status(TERMS, date(2021, 3, 15), rows)  # month 15 is due in March 2021
    assert s.current_month == 15 and s.months_paid == 14
    assert s.balance == rows[13].closing == rows[14].opening
    assert s.insurance_paid == 140
    assert s.interest_paid == sum(r.interest for r in rows[6:14])
    assert s.capitalized_interest == sum(r.interest for r in rows[:6])
    assert abs(s.principal_repaid - sum(r.principal for r in rows[:14])) < Decimal("1e-9")
    assert s.payoff_date == date(2029, 12, 31)
    assert status(TERMS, date(2019, 1, 1), rows).balance == TERMS.principal
    assert status(TERMS, date(2031, 1, 1), rows).balance == 0
    first, *_, last = yearly(rows)
    assert first[0] == 2020 and last[0] == 2029 and last[4] == 0


def test_invalid_terms() -> None:
    with pytest.raises(ValueError):
        LoanTerms(Decimal(1000), Decimal("0.01"), 12, 12, date(2020, 1, 1))
    assert annuity(Decimal(1200), Decimal(0), 12) == 100


def test_holding_and_operation() -> None:
    holding = Holding("a", "Fund", Decimal(500), Decimal(200), "EUR", Decimal("0.05"))
    assert holding.gross_value == 100_000 and holding.value == 95_000
    loan = Loan("l", "EUR", TERMS)
    op = operation(holding, loan, Decimal("0.95"), date(2026, 1, 1), date(2021, 3, 1))
    assert op.value_chf_minor == 90_250_00
    assert op.loan_balance == op.loan_status.balance  # type: ignore[union-attr]
    assert op.equity == 95_000 - op.loan_balance  # type: ignore[operator]
    assert op.loan_to_value == (op.loan_balance / 95_000).quantize(Decimal("0.0001"))  # type: ignore[operator]
    no_rate = operation(holding, None, None, None, date(2021, 3, 1))
    assert no_rate.value_chf_minor is None and no_rate.equity == 95_000
    with pytest.raises(ValueError):
        Holding("a", "x", Decimal(1), Decimal(1), "EUR", Decimal(1))


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        yield Repository(database)


def test_storage_and_summary(repo: Repository) -> None:
    asset = repo.create_account("Fund shares", AccountSide.ASSET, "real_estate", "X")
    debt = repo.create_account("Fund loan", AccountSide.LIABILITY, "mortgage", "X")
    repo.set_balance(date(2021, 3, 1), asset, 90_000_00)
    holding = Holding(
        asset,
        "Fund",
        Decimal(500),
        Decimal(200),
        "EUR",
        Decimal("0.05"),
        purchase_unit_price=Decimal(210),
        loan_account_id=debt,
    )
    backup = repo.commit_real_estate(
        holding, Loan(debt, "EUR", TERMS), (date(2021, 3, 1), Decimal("0.95"))
    )
    assert Path(backup).is_file()
    assert repo.real_estate_holdings() == [holding]
    assert repo.loans() == [Loan(debt, "EUR", TERMS)]
    assert repo.fx_rate("EUR") == (Decimal("0.95"), date(2021, 3, 1))
    assert repo.fx_rate("chf") == (Decimal(1), None)

    [view] = real_estate_summary(repo, date(2021, 3, 15))
    op = view.operation
    assert op.unrealized == 95_000 - 105_000
    assert view.asset_difference_minor == 250_00  # 90'250 computed vs 90'000 on the sheet
    assert view.loan_balance is None and view.loan_name == "Fund loan"

    with pytest.raises(RefusedChangeError):
        repo.set_fx_rate("EUR", date(2021, 3, 1), Decimal(0))
    repo.delete_loan(debt)
    repo.delete_holding(asset)
    assert repo.real_estate_holdings() == [] and repo.loans() == []


def _sheets() -> tuple[list[tuple], list[tuple], list[tuple]]:
    amortization = [
        ("Loan Assumptions", None),
        ("Loan amount (€)", 100000),
        ("Annual interest rate", 0.03),
        ("Total term (months)", 120),
        ("Deferral period (months, no principal/interest payment)", 6),
        ("Monthly loan insurance (paid every month, incl. deferral)", 10),
        ("Month", "Date", "Beginning Balance"),
        (1, datetime(2020, 1, 31), 100000),
    ]
    values = [
        ("Fund", 90250.0, None, "Fund loan", 85000.0, "Haircut", 0.95),
        (None, None, None, None, None, "Valeur de retrait", 200),
        (None, None, None, None, None, "Number of shares", 500),
    ]
    formulas = [
        ("Fund", "=M3*M4*M1*V1", None, "Fund loan", "=V1*Amortization!B12", "Haircut", 0.95),
        (None,) * 7,
        (None,) * 7,
    ]
    return amortization, values, formulas


def test_workbook_reader() -> None:
    amortization, values, formulas = _sheets()
    staged = parse_real_estate(
        amortization, values, formulas, Decimal("0.95"), "wb.xlsx", date(2021, 3, 1)
    )
    assert staged.errors == []
    assert (staged.asset_name, staged.loan_name, staged.currency) == ("Fund", "Fund loan", "EUR")
    assert (staged.units, staged.unit_value, staged.haircut) == (500, 200, Decimal("0.05"))
    assert staged.terms == TERMS
    assert staged.value == 95_000
    assert staged.warnings and "Loan balance" in staged.warnings[0]  # 85'000 is not the schedule

    broken = parse_real_estate([("nothing",)], [], [], None)
    assert len(broken.errors) == 3
