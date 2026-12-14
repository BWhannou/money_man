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
    assert len(list((tmp_path / "out").glob("*.csv"))) == 3
