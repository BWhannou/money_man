from pathlib import Path

import synthetic_workbook as synthetic

from money_man.cli import import_workbook


def test_preview_writes_nothing(tmp_path: Path, capsys) -> None:
    workbook = synthetic.write(tmp_path / "synthetic.xlsx")
    database = tmp_path / "money.sqlite3"

    assert import_workbook([str(workbook), "--database", str(database)]) == 0

    assert not database.exists()
    output = capsys.readouterr().out
    assert "Reconciled with the workbook: 2/2" in output
    assert "Preview only" in output


def test_commit_writes_the_database(tmp_path: Path, capsys) -> None:
    workbook = synthetic.write(tmp_path / "synthetic.xlsx")
    database = tmp_path / "money.sqlite3"

    code = import_workbook([str(workbook), "--commit", "--database", str(database)])

    assert code == 0
    assert database.is_file()
    assert "Snapshots: 2 created" in capsys.readouterr().out


def test_errors_block_the_commit(tmp_path: Path) -> None:
    data = synthetic.sheets()
    data["Graphs"][3][3] = -1.0
    workbook = synthetic.write(tmp_path / "bad.xlsx", data)
    database = tmp_path / "money.sqlite3"

    assert import_workbook([str(workbook), "--commit", "--database", str(database)]) == 1
    assert not database.exists()


def test_backup_restore_and_export(tmp_path: Path, capsys) -> None:
    from money_man.cli import backup, export, restore

    workbook = synthetic.write(tmp_path / "synthetic.xlsx")
    database = tmp_path / "money.sqlite3"
    import_workbook([str(workbook), "--commit", "--database", str(database)])
    capsys.readouterr()

    assert backup(["--database", str(database)]) == 0
    saved = Path(capsys.readouterr().out.strip())
    assert saved.is_file()

    assert restore(["--database", str(database)]) == 0
    assert str(saved) in capsys.readouterr().out

    assert restore([str(saved), "--database", str(database)]) == 0
    assert "previous state is saved" in capsys.readouterr().out

    assert export([str(tmp_path / "out"), "--database", str(database)]) == 0
    assert len(list((tmp_path / "out").glob("*.csv"))) == 4


def test_import_statement_preview_commit_and_repeat(tmp_path, capsys) -> None:
    from test_statement_import import SWISSCARD

    from money_man.cli import import_statement
    from money_man.data.database import Database
    from money_man.data.repository import Repository
    from money_man.models.account import AccountSide

    db = tmp_path / "money.sqlite3"
    with Database(db) as database:
        database.migrate()
        Repository(database).create_account(
            "SC credit card", AccountSide.LIABILITY, "credit_card", "Cards"
        )
    path = tmp_path / "sc.csv"
    path.write_text(SWISSCARD, encoding="utf-8")

    assert import_statement([str(path), "--database", str(db)]) == 0
    assert "Preview only" in capsys.readouterr().out
    assert import_statement([str(path), "--database", str(db), "--commit"]) == 2  # no account
    args = [str(path), "--account", "sc credit card", "--database", str(db), "--commit"]
    assert import_statement(args) == 0
    assert "3 new, 0 already there" in capsys.readouterr().out
    assert import_statement(args) == 0
    assert "0 new, 3 already there" in capsys.readouterr().out


def test_import_budget_from_workbook(tmp_path, capsys) -> None:
    from openpyxl import Workbook
    from test_budget_engine import budget_rows

    from money_man.cli import import_budget

    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "Budget"
    for row in budget_rows():
        sheet.append(list(row))
    path = tmp_path / "Personal_Finance.xlsm"
    workbook.save(path)
    db = tmp_path / "money.sqlite3"

    assert import_budget([str(path), "--database", str(db)]) == 0
    assert "Income: 2 categories, 6'250.50 per month" in capsys.readouterr().out
    assert (
        import_budget([str(path), "--database", str(db), "--from-month", "2026-03", "--commit"])
        == 0
    )
    assert "Categories created: 5" in capsys.readouterr().out
