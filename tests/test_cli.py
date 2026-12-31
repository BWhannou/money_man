from datetime import date
from decimal import Decimal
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


def test_import_equity_preview_and_commit(tmp_path, capsys) -> None:
    from test_equity_analysis import export_text

    from money_man.cli import import_equity
    from money_man.data.database import Database
    from money_man.data.repository import Repository
    from money_man.models.account import AccountSide

    db = tmp_path / "money.sqlite3"
    with Database(db) as database:
        database.migrate()
        Repository(database).create_account(
            "Employer shares", AccountSide.ASSET, "employee_equity", "X"
        )
    path = tmp_path / "PortfolioDetails.csv"
    path.write_text(export_text(), encoding="utf-8")

    from money_man.data.market_prices import Quote

    def yahoo(symbol: str):
        if symbol == "UBSG.SW":
            return Quote(symbol, "UBS GROUP N", "CHF", Decimal("31"), date(2026, 12, 15))
        return None

    # Offline (the tests' default): the portal price is the fallback, and is said so.
    assert import_equity([str(path), "--database", str(db)]) == 0
    out = capsys.readouterr().out
    assert "2023        57           0" in out and "38.4%" in out
    assert "Jane" not in out
    assert (
        "Employer shares on 2026-12-14: 20 shares at CHF 30.00 (Yahoo unreachable: portal "
        "price) = CHF 600.00 (not on the balance sheet yet)"
    ) in out

    args = [str(path), "--database", str(db), "--commit"]
    assert import_equity([*args, "--keep-balance"], fetch=yahoo) == 0
    out = capsys.readouterr().out
    assert "3 purchases, 6 awards" in out and "Balance of" not in out
    assert import_equity(args, fetch=yahoo) == 0
    assert "Balance of Employer shares on 2026-12-14 set to CHF 620.00" in capsys.readouterr().out
    with Database(db) as database:
        repo = Repository(database)
        assert repo.latest_price("UBSG") == (Decimal("31"), date(2026, 12, 15))
        assert repo.price_instruments()[0].quote_symbol == "UBSG.SW"
    assert import_equity([str(path), "--database", str(db)], fetch=yahoo) == 0
    assert "(the balance sheet already shows it)" in capsys.readouterr().out


def test_import_equity_sale_preview_and_commit(tmp_path, capsys, monkeypatch) -> None:
    from test_equity_analysis import export_text, sale_text

    from money_man import cli
    from money_man.data.database import Database
    from money_man.data.equity_import import parse_portfolio_details
    from money_man.data.equity_sale_import import parse_sale_confirmation
    from money_man.data.repository import Repository
    from money_man.models.account import AccountSide

    db = tmp_path / "money.sqlite3"
    with Database(db) as database:
        database.migrate()
        repo = Repository(database)
        shares = repo.create_account("Employer shares", AccountSide.ASSET, "employee_equity", "X")
        repo.commit_equity_plan(shares, parse_portfolio_details(export_text(), "p.csv"))
    pdf = tmp_path / "confirmation.pdf"
    pdf.write_bytes(b"%PDF")

    def fake_pdf(path):
        sale = parse_sale_confirmation(sale_text())
        sale.source_file = "Equatex sale TEST0001"
        return sale

    monkeypatch.setattr(cli, "read_sale_confirmation", fake_pdf)
    assert cli.import_equity_sale([str(pdf), "--database", str(db)]) == 0
    out = capsys.readouterr().out
    assert "sold 42 UBSG on 2026-08-10" in out and "Preview only" in out
    assert "Jane" not in out
    assert cli.import_equity_sale([str(pdf), "--database", str(db), "--commit"]) == 0
    assert "1 sale(s) written." in capsys.readouterr().out
    assert cli.import_equity_sale([str(pdf), "--database", str(db), "--commit"]) == 0
    assert "already imported, skipped" in capsys.readouterr().out


def test_import_investments_needs_the_sheet(tmp_path, capsys) -> None:
    from openpyxl import Workbook

    from money_man.cli import import_investments

    path = tmp_path / "wb.xlsx"
    Workbook().save(path)
    assert import_investments([str(path), "--database", str(tmp_path / "m.sqlite3")]) == 1
    assert "no 'Investments' sheet" in capsys.readouterr().out


def test_import_real_estate(tmp_path, capsys) -> None:
    from datetime import datetime

    from openpyxl import Workbook

    from money_man.cli import import_real_estate
    from money_man.data.database import Database
    from money_man.data.repository import Repository
    from money_man.models.account import AccountSide

    book = Workbook()
    sheet = book.active
    sheet.title = "Balance sheet"
    sheet.append(["Fund", 90250, None, "Fund loan", "=Amortization!B12", "Haircut", 0.95])
    sheet.append([None, None, None, None, None, "Valeur de retrait", 200])
    sheet.append([None, None, None, None, None, "Number of shares", 500])
    amortization = book.create_sheet("Amortization")
    for line in (
        ["Loan amount (€)", 100000],
        ["Annual interest rate", 0.03],
        ["Total term (months)", 120],
        ["Deferral period (months)", 6],
        ["Monthly loan insurance", 10],
        ["Month", "Date"],
        [1, datetime(2020, 1, 31)],
    ):
        amortization.append(line)
    path = tmp_path / "wb.xlsx"
    book.save(path)
    db = tmp_path / "money.sqlite3"
    with Database(db) as database:
        database.migrate()
        repo = Repository(database)
        repo.create_account("Fund", AccountSide.ASSET, "real_estate", "X")
        repo.create_account("Fund loan", AccountSide.LIABILITY, "mortgage", "X")

    assert import_real_estate([str(path), "--database", str(db)]) == 0
    out = capsys.readouterr().out
    assert "500 units x EUR 200 less 5.0% haircut = EUR 95'000.00" in out
    assert "No linked EUR/CHF rate" in out
    assert import_real_estate([str(path), "--database", str(db), "--commit"]) == 0
    assert "Written: Fund and Fund loan" in capsys.readouterr().out
    with Database(db) as database:
        repo = Repository(database)
        assert len(repo.real_estate_holdings()) == 1 and len(repo.loans()) == 1
