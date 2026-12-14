from datetime import date

from money_man.data.repository import EntryRow
from money_man.models.account import AccountSide
from money_man.ui.overview_model import (
    build_overview,
    compact_chf,
    format_chf,
    nice_step,
    value_ticks,
    year_ticks,
)

A, L = AccountSide.ASSET, AccountSide.LIABILITY


def test_format_chf() -> None:
    assert format_chf(25600162) == "CHF 256'001.62"
    assert format_chf(-5) == "-CHF 0.05"
    assert format_chf(150000, signed=True) == "+CHF 1'500.00"
    assert format_chf(0, signed=True) == "CHF 0.00"


def test_compact_labels() -> None:
    assert compact_chf(250000) == "250k"
    assert compact_chf(1_200_000) == "1.2M"
    assert compact_chf(2_000_000) == "2M"
    assert compact_chf(-50000) == "-50k"
    assert compact_chf(0) == "0"


def test_nice_step() -> None:
    assert nice_step(260000) == 100000 or nice_step(260000) == 50000
    assert nice_step(10) == 2


def test_value_ticks_start_at_zero_for_growing_positive_series() -> None:
    ticks = value_ticks(84730, 260382)

    assert ticks[0].value == 0
    assert ticks[-1].value >= 260382
    assert len(ticks) <= 8


def test_value_ticks_hug_data_far_from_zero() -> None:
    ticks = value_ticks(900_000, 1_000_000)

    assert ticks[0].value >= 800_000


def test_value_ticks_cover_negative_values() -> None:
    ticks = value_ticks(-76349.67, -72850.15)

    assert ticks[0].value <= -76349.67 and ticks[-1].value >= -72850.15


def test_year_ticks() -> None:
    assert [t.label for t in year_ticks(date(2023, 6, 15), date(2026, 11, 20))] == [
        "2024",
        "2025",
        "2026",
    ]


def test_build_overview() -> None:
    rows = [
        EntryRow(date(2025, 6, 1), "c", "Cash", A, "Checking", 1, 1000_00),
        EntryRow(date(2026, 6, 1), "c", "Cash", A, "Checking", 1, 3000_00),
        EntryRow(date(2026, 6, 1), "l", "Loan", L, "Loans", 2, 500_00),
    ]

    model = build_overview(rows)

    assert model is not None
    assert model.as_of == date(2026, 6, 1)
    assert model.net_worth_minor == 2500_00
    assert model.assets_minor == 3000_00
    assert model.over_year is not None and model.over_year.amount_minor == 1500_00
    assert [p.net_worth_minor for p in model.points] == [1000_00, 2500_00]


def test_build_overview_without_data() -> None:
    assert build_overview([]) is None
