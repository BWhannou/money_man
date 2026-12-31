from decimal import Decimal

import pytest

from money_man.models.money import (
    amount_text,
    chart_value,
    from_minor,
    round_to_francs,
    round_to_minor,
    to_minor,
)


def test_francs_to_centimes() -> None:
    assert to_minor("1234.5") == 123450 and to_minor(Decimal("-0.05")) == -5
    with pytest.raises(ValueError, match="more than two decimals"):
        to_minor("1.005")
    assert round_to_minor(13.860000000000001) == (1386, False)
    assert round_to_minor(Decimal("1.005")) == (100, True)  # half to even


def test_centimes_to_francs() -> None:
    assert from_minor(123450) == Decimal("1234.5")
    assert amount_text(123450) == "1234.50" and amount_text(-5) == "-0.05"
    assert amount_text(0) == "0.00" and amount_text(-123456789) == "-1234567.89"
    assert amount_text(123456789, grouped=True) == "1'234'567.89"
    assert amount_text(-99, grouped=True) == "-0.99"
    assert chart_value(-123450) == -1234.5


def test_round_to_francs() -> None:
    assert round_to_francs(123449) == 123400 and round_to_francs(123451) == 123500
    assert round_to_francs(150) == 200 and round_to_francs(250) == 200  # half to even
    assert round_to_francs(-123451) == -123500
