from datetime import date

from money_man.data.repository import EntryRow
from money_man.engine.balance_sheet import (
    balance_sheet,
    change_over,
    change_since_previous,
    net_worth_history,
)
from money_man.models.account import AccountSide

A, L = AccountSide.ASSET, AccountSide.LIABILITY


def row(day, account, side, group, order, amount):
    return EntryRow(day, account, account, side, group, order, amount)


ROWS = [
    row(date(2025, 1, 10), "cash", A, "Checking", 1, 1000_00),
    row(date(2025, 1, 10), "loan", L, "Loans", 9, 500_00),
    row(date(2025, 12, 10), "cash", A, "Checking", 1, 1500_00),
    row(date(2025, 12, 10), "loan", L, "Loans", 9, 400_00),
    row(date(2026, 1, 12), "cash", A, "Checking", 1, 1800_00),
    row(date(2026, 1, 12), "fund", A, "Investments", 2, 700_00),
    row(date(2026, 1, 12), "empty", A, "Investments", 3, 0),
    row(date(2026, 1, 12), "loan", L, "Loans", 9, 300_00),
]


def test_history_sums_each_side() -> None:
    history = net_worth_history(ROWS)

    assert [(p.snapshot_date, p.net_worth_minor) for p in history] == [
        (date(2025, 1, 10), 500_00),
        (date(2025, 12, 10), 1100_00),
        (date(2026, 1, 12), 2200_00),
    ]
    assert history[-1].assets_minor == 2500_00
    assert history[-1].liabilities_minor == 300_00


def test_change_since_previous_snapshot() -> None:
    change = change_since_previous(net_worth_history(ROWS))

    assert change is not None
    assert change.since == date(2025, 12, 10)
    assert change.amount_minor == 1100_00


def test_change_over_a_year_uses_last_snapshot_before_cutoff() -> None:
    change = change_over(net_worth_history(ROWS), 365)

    assert change is not None
    assert change.since == date(2025, 1, 10)
    assert change.amount_minor == 1700_00


def test_change_over_is_none_without_old_enough_snapshot() -> None:
    assert change_over(net_worth_history(ROWS[2:]), 365) is None
    assert change_since_previous(net_worth_history(ROWS[:2])) is None


def test_balance_sheet_groups_latest_snapshot_and_hides_zero_lines() -> None:
    sheet = balance_sheet(ROWS)

    assert sheet is not None
    assert sheet.snapshot_date == date(2026, 1, 12)
    assert [(g.side, g.name, g.total_minor) for g in sheet.groups] == [
        (A, "Checking", 1800_00),
        (A, "Investments", 700_00),
        (L, "Loans", 300_00),
    ]
    assert sheet.net_worth_minor == 2200_00


def test_balance_sheet_of_empty_data_is_none() -> None:
    assert balance_sheet([]) is None
