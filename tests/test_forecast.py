"""Deterministic forecast: formula-level tests per valuation method, sequencing, scenarios,
audit, goals (ROADMAP Phase 5 exit criteria). Invented figures."""

from datetime import date

import pytest

from money_man.engine.fixed_costs import FixedCost
from money_man.engine.forecast import (
    OPTIMISTIC,
    PESSIMISTIC,
    AccountState,
    Assumptions,
    ForecastInputs,
    default_method,
    forecast,
    rate_in_name,
    scenario,
)
from money_man.engine.goals import Goal, projected_month, value_of
from money_man.models.month import Month

M = Month.parse

START = date(2026, 12, 15)
FLAT = Assumptions(salary_growth=0.0, spending_growth=0.0, horizon_years=1)


def one(method: str, amount: int, rate: float | None = None, name: str = "A", asset=True):
    return AccountState(name, name, asset, method, rate, amount)


def run(accounts, a=FLAT, **kw):
    return forecast(ForecastInputs(START, accounts, kw.pop("cash", None), **kw), a)


@pytest.mark.parametrize(
    ("method", "rate", "expected"),
    [
        ("interest", 0.03, 10300_00),  # 3 % a year, compounded monthly
        ("equities", None, 10600_00),  # the scenario's 6 %
        ("pension_2", None, 10125_00),  # 1.25 %
        ("pension_3a", None, 10400_00),  # 4 %
        ("employer_shares", 0.10, 11000_00),  # an explicit rate wins
        ("property", None, 10000_00),  # 0 % price growth
        ("flat", 0.5, 10000_00),  # unchanged, whatever the rate
    ],
)
def test_each_valuation_method_compounds_its_annual_rate(method, rate, expected) -> None:
    result = run([one(method, 10000_00, rate)])
    assert abs(result.balances[11]["A"] - expected) <= 12  # monthly rounding, <= 1 ct/month
    audit = result.audit[(2027, "A")]
    assert audit.check() and audit.valuation == result.balances[11]["A"] - 10000_00


def test_interest_rate_from_the_account_name_and_defaults() -> None:
    assert rate_in_name("Livret A (3%)") == 0.03 and rate_in_name("BOA (3,5 %)") == 0.035
    assert rate_in_name("Plain") is None
    result = run([one("interest", 1000_00, name="Saving (1.5%)")])
    assert abs(result.balances[11]["Saving (1.5%)"] - 1015_00) <= 12
    assert default_method("retirement", "Pillar 3a (UBS)") == "pension_3a"
    assert default_method("retirement", "Pillar 2") == "pension_2"
    assert default_method("mortgage", "Loan") == "loan"


def test_cash_sequence_salary_costs_saving_and_surplus() -> None:
    cash = one("flat", 5000_00, name="cash")
    pot = one("flat", 0, name="pot")
    fund = one("equities", 0, 0.0, name="fund")
    rent = FixedCost("r", "Rent", "spending", "Housing", 2000_00, "monthly", M("2020-01"))
    tax = FixedCost("t", "Tax", "tax", None, 1000_00, "monthly", M("2020-01"))
    order = FixedCost("o", "Pot", "saving", None, 300_00, "monthly", M("2020-01"), None, 1, "pot")
    a = Assumptions(
        salary_growth=0.0, spending_growth=0.0, horizon_years=1, allocation={"fund": 1.0}
    )
    result = run(
        [cash, pot, fund],
        a,
        cash="cash",
        salary_minor=6000_00,
        fixed_costs=[rent, tax, order],
        card_minor=500_00,
    )
    # Outflows: 2'000 + 1'000 + 500 = 3'500 a month; ceiling 1.1 x 3'500 = 3'850.
    first = result.balances[0]
    assert first["cash"] == 3850_00 and first["pot"] == 300_00
    # 5'000 + 6'000 - 3'500 - 300 = 7'200; 3'350 above the ceiling invested.
    assert first["fund"] == 3350_00 and result.invested[0] == 3350_00
    cash_audit = result.audit[(2027, "cash")]
    assert cash_audit.check() and cash_audit.income == 12 * 6000_00
    assert cash_audit.spending == 12 * 3500_00
    # Net worth changes by income - spending + valuation: transfers cancel out.
    total = sum(
        e.income - e.spending + e.valuation for (y, _), e in result.audit.items() if y == 2027
    )
    assert result.net_worth[-1] - result.opening_net_worth == total


def test_growth_steps_once_a_year_and_scenarios_shift() -> None:
    cash = one("flat", 0, name="cash")
    a = Assumptions(salary_growth=0.10, spending_growth=0.0, horizon_years=2)
    result = run([cash], a, cash="cash", salary_minor=1000_00)
    assert result.audit[(2027, "cash")].income == 12 * 1000_00
    assert result.audit[(2028, "cash")].income == 12 * 1100_00
    base = Assumptions()
    low, high = scenario(base, PESSIMISTIC), scenario(base, OPTIMISTIC)
    assert low.returns["equities"] < base.returns["equities"] < high.returns["equities"]
    assert low.spending_growth > base.spending_growth > high.spending_growth
    assert Assumptions.from_json(high.to_json()) == high


def test_loan_follows_its_schedule_and_vesting_adds_shares() -> None:
    cash = one("flat", 10000_00, name="cash")
    debt = one("loan", 5000_00, name="debt", asset=False)
    shares = one("employer_shares", 0, 0.0, name="shares")
    months = {"2027-01": (50_00, 400_00, 4600_00), "2027-02": (49_00, 401_00, 4199_00)}
    result = run(
        [cash, debt, shares],
        Assumptions(
            salary_growth=0.0,
            spending_growth=0.0,
            horizon_years=1,
            returns={"employer_shares": 0.0},
        ),
        cash="cash",
        loan_account_id="debt",
        loan_months=months,
        scpi_monthly_minor=100_00,
        equity_account_id="shares",
        vesting=[(date(2027, 2, 10), 700_00)],
    )
    assert result.balances[0]["debt"] == 4600_00 and result.balances[1]["debt"] == 4199_00
    assert result.balances[1]["shares"] == 700_00
    debt_audit = result.audit[(2027, "debt")]
    assert debt_audit.check() and debt_audit.transfers_in == 801_00
    assert debt_audit.valuation == 0
    # Cash: + SCPI 100/month, - interest, - principal.
    assert result.balances[1]["cash"] == 10000_00 + 200_00 - 99_00 - 801_00


def test_goal_projected_month() -> None:
    fund = one("interest", 10000_00, 0.12, name="fund")
    result = run([fund], Assumptions(horizon_years=2))
    goal = Goal("g", "Grow", "account_growth", "fund", 1000_00, period_start=START)
    month = projected_month(goal, result, baseline=10000_00)
    assert month == "2027-11"  # 1.12 ** (k / 12) >= 1.10 from k = 10.1: the 11th month
    nw = Goal("n", "NW", "net_worth_increase", None, 60000_00, 80000_00, START)
    assert projected_month(nw, result, baseline=10000_00) is None
    assert value_of(nw, {}, 70000_00, 10000_00) == 60000_00
    debt = Goal("d", "Debt", "debt_balance", "x", 100_00)
    assert debt.reached(50_00) and not debt.reached(150_00)


def test_employer_pension_contribution_goes_into_pillar_2() -> None:
    pension = one("flat", 0, name="P2")
    a = Assumptions(salary_growth=0.10, spending_growth=0.0, horizon_years=2)
    result = run(
        [pension],
        a,
        pension_minor=100_00,
        pension_account_id="P2",
        employer_pension_minor=80_00,
    )
    # 12 months at 180, then 12 at 198 (salary growth 10 %).
    assert result.balances[11]["P2"] == 12 * 180_00
    assert result.balances[23]["P2"] == 12 * 180_00 + 12 * 198_00
    first_year = result.audit[(2027, "P2")]
    assert first_year.income == 12 * 180_00 and first_year.check()


def _cash_and_fund(**kw):
    cash = one("flat", 5000_00, name="cash")
    fund = one("equities", 10000_00, 0.06, name="fund")
    rent = FixedCost("r", "Rent", "spending", "Housing", 2000_00, "monthly", M("2020-01"))
    a = Assumptions(
        salary_growth=0.0, spending_growth=0.0, horizon_years=1, allocation={"fund": 1.0}
    )
    return run([cash, fund], a, cash="cash", salary_minor=6000_00, fixed_costs=[rent], **kw)


def test_one_off_payment_is_kept_back_then_paid() -> None:
    plain = _cash_and_fund()
    # A tax bill of 4'000 in March 2027, and one later in the start month (counted in January).
    bill = _cash_and_fund(planned=[(date(2027, 3, 31), -4000_00), (date(2026, 12, 20), -500_00)])
    january, march = 0, 2
    # Ceiling 1.1 x 2'000 = 2'200; in January the March bill is kept in cash too.
    assert plain.balances[january]["cash"] == 2200_00
    assert bill.balances[january]["cash"] == 2200_00 + 4000_00
    assert bill.monthly_audit[("2027-01", "cash")].spending == 2000_00 + 500_00
    # After paying it in March, the cash is back at the ceiling.
    assert bill.balances[march]["cash"] == 2200_00
    assert bill.monthly_audit[("2027-03", "cash")].spending == 2000_00 + 4000_00
    # A payment before the start (already in the balance) is ignored.
    past = _cash_and_fund(planned=[(date(2026, 12, 1), -4000_00)])
    assert past.net_worth == plain.net_worth


def test_monthly_audit_adds_up_and_explains_net_worth() -> None:
    result = _cash_and_fund(planned=[(date(2027, 5, 10), 1000_00)])
    previous = result.opening_net_worth
    for month, nw in zip(result.months, result.net_worth, strict=True):
        for (m, _), e in result.monthly_audit.items():
            if m == month:
                assert e.check()
        totals = result.month_totals(month)
        assert totals.transfers_in == totals.transfers_out  # own accounts cancel out
        assert nw - previous == totals.income - totals.spending + totals.valuation
        previous = nw
    may = result.month_totals("2027-05")
    assert may.income == 6000_00 + 1000_00
    # The months add up to the year.
    assert sum(result.month_totals(m).valuation for m in result.months if m[:4] == "2027") == sum(
        e.valuation for (y, _), e in result.audit.items() if y == 2027
    )


def test_vesting_is_kept_apart_from_the_contributions() -> None:
    equity = one("flat", 0, name="eq")
    result = run(
        [equity],
        equity_minor=300_00,
        equity_account_id="eq",
        vesting=[(date(2027, 3, 1), 1000_00)],
    )
    march = result.months.index("2027-03")
    vested = result.vesting_income[march]  # grown at the employer-shares rate to March
    assert vested > 1000_00 and sum(result.vesting_income) == vested
    assert result.monthly_audit[("2027-03", "eq")].income == 300_00 + vested
    assert result.monthly_audit[("2027-04", "eq")].income == 300_00
