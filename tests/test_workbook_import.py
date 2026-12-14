from datetime import date
from pathlib import Path

import synthetic_workbook as synthetic

from money_man.data.workbook_import import parse_sheets, read_workbook
from money_man.models.account import AccountSide


def parse(data=None, current_as_of=None):
    return parse_sheets(data or synthetic.sheets(), "synthetic.xlsx", current_as_of)


def codes(result, severity):
    return {issue.code for issue in result.issues if issue.severity == severity}


def test_reads_accounts_from_balance_sheet_groups() -> None:
    result = parse()
    accounts = {a.source_name: a for a in result.accounts}

    assert [a.source_name for a in result.accounts if a.active] == [
        "Test current account",
        "Test second account",
        "Test savings",
        "UBS shares",
        "Test property",
        "Test credit card",
        "Other card",
        "Test mortgage",
    ]
    assert accounts["Test savings"].group_name == "Saving Accounts"
    assert accounts["Test savings"].account_type == "savings"
    assert accounts["UBS shares"].account_type == "employee_equity"
    assert accounts["Test mortgage"].side == AccountSide.LIABILITY
    assert accounts["Test mortgage"].account_type == "mortgage"


def test_history_only_account_is_imported_as_closed() -> None:
    closed = {a.source_name: a for a in parse().accounts}["Closed fund"]

    assert closed.active is False
    assert closed.group_name == "Closed accounts"
    assert closed.side == AccountSide.ASSET


def test_snapshot_entries_are_normalised() -> None:
    result = parse()
    jan, feb = result.snapshots
    jan_entries = {e.source_name: e.amount_minor for e in jan.entries}
    feb_entries = {e.source_name: e.amount_minor for e in feb.entries}

    assert jan.snapshot_date == date(2026, 1, 15)
    assert jan_entries["Test current account"] == -5000  # side flipped
    assert jan_entries["Test savings"] == 400033  # 4000.333 rounded
    assert jan_entries["Test credit card"] == 0  # blank
    assert feb_entries["Test current account"] == 120010  # float noise, not rounding
    assert jan.rounded_entries == 1
    assert feb.rounded_entries == 0


def test_anomalies_are_reported_as_warnings_only() -> None:
    result = parse()

    assert result.errors == []
    assert codes(result, "warning") == {"side_flipped", "blank_amount", "rounded"}


def test_net_worth_reconciles_with_graphs_sheet() -> None:
    result = parse()

    assert [(r.snapshot_date, r.computed_minor, r.matches) for r in result.reconciliation] == [
        (date(2026, 1, 15), -7634967, True),
        (date(2026, 2, 15), -7285015, True),
    ]


def test_reconciliation_difference_is_an_error() -> None:
    data = synthetic.sheets()
    data["Graphs"][3][3] = -72000.00

    result = parse(data)

    assert "reconciliation" in codes(result, "error")


def test_current_balance_sheet_becomes_a_snapshot() -> None:
    result = parse(current_as_of=date(2026, 3, 1))
    current = result.snapshots[-1]

    assert current.source == "workbook-current"
    assert current.snapshot_date == date(2026, 3, 1)
    # 109000.62 (3000.125 rounds to even) - 80200.00
    assert result.reconciliation[-1].computed_minor == 2880062
    assert result.reconciliation[-1].matches
    assert result.errors == []


def test_current_snapshot_cannot_reuse_a_history_date() -> None:
    result = parse(current_as_of=date(2026, 2, 15))

    assert "current_date_taken" in codes(result, "error")


def test_account_outside_mapped_groups_is_an_error() -> None:
    data = synthetic.sheets()
    data["Balance sheet"][15][1] = 120000  # Total Assets no longer matches the lines

    assert "balance_sheet_total" in codes(parse(data), "error")


def test_unexpected_history_header_is_an_error() -> None:
    data = synthetic.sheets()
    data["snapshots"][0] = ["Day", "Side", "Item", "Value"]

    assert "history_header" in codes(parse(data), "error")


def test_missing_sheet_is_an_error() -> None:
    data = synthetic.sheets()
    del data["snapshots"]

    assert "missing_sheet" in codes(parse(data), "error")


def test_reads_an_xlsx_file(tmp_path: Path) -> None:
    path = synthetic.write(tmp_path / "synthetic.xlsx")

    result = read_workbook(path)

    assert result.errors == []
    assert len(result.snapshots) == 2
    assert all(r.matches for r in result.reconciliation)
