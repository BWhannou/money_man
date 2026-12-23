from datetime import date

import pytest

from money_man.models.month import Month, month_text


def test_parse_and_text() -> None:
    assert Month.parse("2026-12") == Month(2026, 12) and str(Month(2026, 1)) == "2026-01"
    assert Month.parse(" 2026-02 ") == Month(2026, 2)
    for bad in ("2026-13", "2026-00", "2026-1", "26-01", "2026/01", "", "2026-01-01"):
        with pytest.raises(ValueError, match="is not a month"):
            Month.parse(bad)
    with pytest.raises(ValueError):
        Month(2026, 13)
    assert Month.of(date(2026, 12, 18)) == Month(2026, 12)
    assert month_text(date(2026, 3, 9)) == "2026-03"


def test_arithmetic_across_years() -> None:
    december = Month(2026, 12)
    assert december + 1 == Month(2027, 1) and december - 12 == Month(2025, 12)
    assert Month(2027, 1) - 1 == december and december + 0 == december
    assert Month(2027, 3) - december == 3 and december - Month(2027, 3) == -3
    assert Month(2025, 12) < december < Month(2027, 1)
    assert Month.from_index(december.index) == december
    assert [str(m) for m in Month(2026, 11).until(Month(2027, 2))] == [
        "2026-11",
        "2026-12",
        "2027-01",
        "2027-02",
    ]
    assert list(december.until(Month(2026, 11))) == []


def test_days_of_the_month() -> None:
    february = Month(2027, 2)
    assert february.days == 28 and Month(2028, 2).days == 29
    assert february.first_day == date(2027, 2, 1) and february.last_day == date(2027, 2, 28)
    assert february.day(31) == date(2027, 2, 28) and february.day(20) == date(2027, 2, 20)
    assert february.day(0) == date(2027, 2, 1)
    assert date(2027, 2, 14) in february and date(2027, 3, 1) not in february
