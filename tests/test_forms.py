from datetime import date

import pytest

from money_man.ui.forms import parse_amount, parse_date


@pytest.mark.parametrize(
    ("text", "minor"),
    [
        ("1234", 1234_00),
        ("1'234.50", 1234_50),
        ("1 234,50", 1234_50),
        ("CHF 12.30", 12_30),
        ("-50", -50_00),
        ("1,234.5", 1234_50),
    ],
)
def test_parse_amount(text: str, minor: int) -> None:
    assert parse_amount(text) == minor


@pytest.mark.parametrize("text", ["", "abc", "1.234", "12.345"])
def test_parse_amount_rejects(text: str) -> None:
    with pytest.raises(ValueError):
        parse_amount(text)


def test_parse_amount_positive_only() -> None:
    with pytest.raises(ValueError, match="positive"):
        parse_amount("-1", allow_negative=False)


def test_parse_date() -> None:
    assert parse_date("2026-12-14") == date(2026, 12, 14)
    assert parse_date("14.12.2026") == date(2026, 12, 14)
    with pytest.raises(ValueError):
        parse_date("2026-13-01")
