"""Distributions against a loan's interest and insurance, in CHF. Invented figures."""

from datetime import date
from decimal import Decimal as D

import pytest

from money_man.engine.carry import Receipt, balance_effect, carry_years, rate_on
from money_man.engine.loan import LoanMonth


def month(day: date, interest: str, principal: str, insurance: str = "10") -> LoanMonth:
    return LoanMonth(
        1,
        day,
        D(0),
        D(interest) + D(principal),
        D(interest),
        D(principal),
        D(insurance),
        D(0),
        False,
    )


def test_a_year_in_chf_and_what_the_rate_changed() -> None:
    rows = [month(date(2025, m, 5), "90", "200") for m in range(1, 13)]
    rows.append(month(date(2026, 1, 5), "88", "202"))  # after ``until``: left out
    receipts = [Receipt(date(2025, m, 28), D("400"), D("400") * D("0.95")) for m in (1, 4, 7, 10)]
    rates = {"2024-11": D("1.05"), "2025-01": D("0.95")}  # the later months take 0.95
    years = carry_years(receipts, rows, rates, D("1.05"), date(2025, 12, 31))
    assert [y.year for y in years] == [2025]
    y = years[0]
    assert (y.months, y.payments, y.rate) == (12, 4, D("0.95"))
    assert y.cost == D("1200") and y.cost_chf == D("1140")  # (90 + 10) x 12, at 0.95
    assert y.distributions_chf == D("1520") and y.net_chf == D("380")
    assert y.coverage == pytest.approx(D("1520") / D("1140"))
    assert y.added == D("1200") + D("2400") - D("1600")  # 2'000 EUR put in
    assert y.added_chf == D("1900")
    # At the purchase rate 1.05 the same 2'000 EUR would have cost 2'100 CHF: 200 lighter.
    assert y.rate_effect_chf == D("-200")


def test_rates_and_the_balance_sheet() -> None:
    assert rate_on({"2025-01": D("0.95")}, "2025-06") == D("0.95")
    assert rate_on({"2025-01": D("0.95")}, "2024-12") is None
    with pytest.raises(ValueError):
        carry_years(
            [], [month(date(2020, 1, 5), "1", "1")], {"2025-01": D(1)}, D(1), date(2026, 1, 1)
        )
    effect = balance_effect(D("140000"), D("180000"), D("0.9"), D("1.05"))
    assert effect.loan == D("-27000") and effect.value == D("-21000")
    assert effect.equity == D("6000")  # a loan larger than the value: a falling rate helps
