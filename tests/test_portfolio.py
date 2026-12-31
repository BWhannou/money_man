"""Positions, prices, allocation, and the Investments-sheet reader (invented data)."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from openpyxl import Workbook

from money_man.data.database import Database
from money_man.data.investments_import import parse_investments, read_investments
from money_man.data.repository import RefusedChangeError, Repository
from money_man.models.account import AccountSide
from money_man.services.investments import account_portfolios

D = date(2026, 12, 14)


def sheet() -> tuple[list[tuple], list[tuple], dict[str, dict[str, str]]]:
    """Rows as openpyxl returns them: values, formulas, and the linked instruments in C."""
    header = (
        None,
        None,
        None,
        "Saving Repartition",
        "Target Amount",
        "Cost \n(+ Commission)",
        "Volume",
        "Price",
        "Current Value",
        "Current Repartition",
        "Expense Ratio",
    )
    values = [
        ("House", 40000) + (None,) * 9,
        (None,) * 11,
        header,
        ("World stocks", 0.6, "#VALUE!", 0.6, None, 1000.0, 10, 125.0, 1250.0, None, 0.0006),
        (None, None, "#VALUE!", 0.0, None, 500.0, 5, 90.0, 450.0, None, 0.0020000000000000001),
        (None, None, "#VALUE!", 0.0, None, 300.0, 4, 100.0, 400.0, None, 0.0),  # employer
        ("Bonds", 0.4, "#VALUE!", 0.4, None, 0.0, 0, 50.0, 0.0, None, 0.001),  # target only
        (None, None, "#VALUE!", 0.0, None, 0.0, 0, 20.0, 0.0, None, 0.001),  # nothing
        (None,) * 7 + ("Total",) + (None,) * 3,
    ]
    formulas = [tuple(v) for v in values]
    formulas[3] = ("World stocks", "=SUM(D4:D6)") + values[3][2:]
    formulas[6] = ("Bonds", "=SUM(D7:D8)") + values[6][2:]
    linked = {
        "C4": {
            "Ticker symbol": "WRLD",
            "Name": "World ETF",
            "Currency": "USD",
            "Instrument type": "ETF",
        },
        "C5": {"Ticker symbol": "SWIS", "Name": "Swiss ETF", "Currency": "CHF"},
        "C6": {"Ticker symbol": "UBSG", "Name": "Employer"},
        "C7": {"Ticker symbol": "BOND", "Name": "Bond ETF"},
        "C8": {"Ticker symbol": "NONE", "Name": "Unused"},
    }
    return values, formulas, linked


def test_investments_sheet_is_read_in_chf() -> None:
    values, formulas, linked = sheet()
    staged = parse_investments(values, formulas, linked, Decimal("0.8"), "wb.xlsm")

    assert staged.errors == []
    rows = [
        (
            p.instrument_id,
            p.asset_class,
            p.quantity,
            p.price,
            p.value_minor,
            p.cost_basis_minor,
            p.target_weight,
            p.expense_ratio,
        )
        for p in staged.positions
    ]
    assert rows == [
        (
            "WRLD",
            "World stocks",
            10,
            Decimal("100.000000"),
            1000_00,
            800_00,
            Decimal("0.6"),
            Decimal("0.0006"),
        ),
        (
            "SWIS",
            "World stocks",
            5,
            Decimal("72.000000"),
            360_00,
            400_00,
            Decimal("0"),
            Decimal("0.002"),
        ),
        ("BOND", "Bonds", 0, Decimal("0"), 0, 0, Decimal("0.4"), Decimal("0.001")),
    ]
    assert staged.total_minor == 1360_00
    assert any("UBSG" in n for n in staged.notes) and any("NONE" in n for n in staged.notes)


def test_investments_sheet_errors(tmp_path: Path) -> None:
    values, formulas, linked = sheet()
    assert parse_investments(values, formulas, linked, None).errors
    assert parse_investments(values[3:], formulas[3:], linked, Decimal(1)).errors
    path = tmp_path / "no-sheet.xlsx"
    Workbook().save(path)
    assert read_investments(path).errors == ["The workbook has no 'Investments' sheet."]


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        yield Repository(database)


def test_positions_reconcile_with_the_balance_sheet(repo: Repository) -> None:
    house = repo.create_account("House", AccountSide.ASSET, "investment", "Family")
    repo.set_balance(D, house, 1360_00)
    values, formulas, linked = sheet()
    staged = parse_investments(values, formulas, linked, Decimal("0.8"))

    backup, written = repo.commit_investments(house, staged, D)

    assert written == 3 and Path(backup).exists()
    [portfolio] = account_portfolios(repo)
    assert portfolio.value_minor == 1360_00 and portfolio.cost_minor == 1200_00
    assert portfolio.difference_minor == 0 and portfolio.reconciled
    assert portfolio.missing_prices == ()  # BOND: a target with no units, needs no price
    assert portfolio.weighted_expense_ratio == Decimal("0.0010")  # (0.0006x1000 + 0.002x360)/1360
    allocation = {a.asset_class: (a.weight, a.target) for a in portfolio.allocation()}
    assert allocation == {
        "World stocks": (Decimal("1.0000"), Decimal("0.6")),
        "Bonds": (Decimal("0.0000"), Decimal("0.4")),
    }

    repo.set_price("WRLD", date(2026, 12, 20), Decimal("110"))
    [portfolio] = account_portfolios(repo)
    assert portfolio.value_minor == 1460_00
    assert portfolio.difference_minor == 100_00 and not portfolio.reconciled
    assert portfolio.oldest_price == D


def test_position_editing(repo: Repository) -> None:
    house = repo.create_account("House", AccountSide.ASSET, "investment", "Family")
    repo.save_position(house, "vt", Decimal("3"), 300_00, "Stocks", Decimal("0.5"), "World")
    repo.save_position(house, "VT", Decimal("4"), 400_00, "Stocks")  # same position, updated
    [position] = repo.list_positions()
    assert (position.instrument_id, position.quantity, position.name) == ("VT", 4, "World")
    assert position.price is None and position.value_minor == 0

    with pytest.raises(RefusedChangeError):
        repo.save_position(house, "VT", Decimal("-1"), 0, "Stocks")
    with pytest.raises(RefusedChangeError):
        repo.save_position(house, "VT", Decimal("1"), 0, "Stocks", Decimal("1.5"))
    with pytest.raises(RefusedChangeError):
        repo.set_price("NOPE", D, Decimal(1))
    with pytest.raises(RefusedChangeError):
        repo.delete_account(house)  # it has a position

    repo.delete_position(position.id)
    assert repo.list_positions() == []
