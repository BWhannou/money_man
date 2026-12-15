"""Payslips, SCPI income and the cash flow statement. All data is invented."""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from money_man.cli import payslip_replacements
from money_man.data.database import Database
from money_man.data.income_import import convert, parse_scpi_table
from money_man.data.market_prices import History
from money_man.data.payslip_import import parse_payslip
from money_man.data.repository import RefusedChangeError, Repository
from money_man.engine.cash_flow_statement import PeriodInputs, add, statement
from money_man.models.account import AccountSide


def payslip_text(month: str = "Juin 2026", paid: str = "4'000.00") -> str:
    """A payslip laid out like pypdf's layout text, with garbled accents."""
    return f"""
                                                              Example Employer AG
          Monsieur
          Sample Jane
          rue de l'Exemple 1
          1000 Lausanne
          D�compte de paie: {month}
          N� personnel 00000000
          Libell�                         Taux / Base    Nombre / %      Montant        Somme
          Salaire mensuel                                                 8'000.00
          Prix d'achat action EP             900.00-
          Valeur escompt actions EP          800.00
          BRUT                                                                          8'000.00
          Cotis. AVS                         8'000.00       5.3000          424.00-
          Plan de rentes                                                  500.00-
          Charges sociales                                                              924.00-
          NET                                                                           7'076.00
          Imp�t � la source       48'000.00      15.00           7'200.00-
          Imp�t � la source pay�                         {paid}
          Contribution salaire EP            8'000.00       7.00            560.00-
          Indemnit�s et retenues                                                     3'760.00-
          Net � payer                                                                3'316.00
          Bonification / D�bit             Valeur 20.06.2026                         3'316.00
          Example Bank                       243            000.000.00X                3'316.00
    """


def test_payslip_parser_reads_only_the_pay_lines() -> None:
    slip = parse_payslip(payslip_text())
    assert slip.errors == [] and slip.issues == []
    assert slip.month == date(2026, 6, 1) and slip.pay_date == date(2026, 6, 20)
    assert (slip.gross_minor, slip.social_minor, slip.pension_minor) == (8000_00, 924_00, 500_00)
    assert slip.social_excl_pension_minor == 424_00
    assert slip.tax_minor == 3200_00  # 7'200 cumulative - 4'000 already paid
    assert (slip.equity_minor, slip.other_minor, slip.net_pay_minor) == (560_00, 0, 3316_00)
    assert slip.source_ref == "Payslip 2026-06"
    assert "Sample" not in repr(slip) and "00000000" not in repr(slip)

    # A wrong total is refused; a month without tax already paid takes the whole tax.
    bad = parse_payslip(payslip_text().replace("3'316.00\n          Bonif", "3'000.00\n Bonif"))
    assert bad.errors and "net pay is 3000.00" in bad.errors[0]
    february = parse_payslip(payslip_text("F�vrier 2026").replace("  4'000.00\n", "\n"))
    assert february.month == date(2026, 2, 1)
    assert parse_payslip("no title").errors

    # A cash buy-in into the equity plan is an equity contribution too, not "other".
    buy_in = parse_payslip(
        payslip_text()
        .replace(
            "560.00-\n",
            "560.00-\n          Contribution Cash A. EP                    1'000.00-\n",
        )
        .replace("3'760.00-", "4'760.00-")
        .replace("3'316.00", "2'316.00")
    )
    assert buy_in.errors == [] and buy_in.issues == []
    assert (buy_in.equity_minor, buy_in.other_minor) == (1560_00, 0)


def test_payslips_are_stored_and_replaced(tmp_path: Path) -> None:
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        repo.commit_payslips([parse_payslip(payslip_text())])
        repo.commit_payslips(
            [
                parse_payslip(
                    payslip_text(paid="4'100.00")
                    .replace("3'760.00-", "3'660.00-")
                    .replace("3'316.00", "3'416.00")
                )
            ]
        )
        [slip] = repo.payslips()
        assert (slip.tax_minor, slip.net_pay_minor) == (3100_00, 3416_00)

        # Two files for one month in one import: the last one is kept.
        first, last = parse_payslip(payslip_text()), parse_payslip(payslip_text())
        assert payslip_replacements([first, last], {s.month for s in repo.payslips()}) == [
            f"Replaces the stored payslip of {slip.month.isoformat()[:7]}",
            f"Several files for {slip.month.isoformat()[:7]}: the last one is kept",
        ]
        assert repo.commit_payslips([first, last])[0] == 1
        [slip] = repo.payslips()
        assert slip.net_pay_minor == 3316_00
        with pytest.raises(RefusedChangeError, match="errors"):
            repo.commit_payslips([parse_payslip("nothing")])


def test_scpi_table_valued_at_each_months_rate() -> None:
    rows = [
        (None, None, None, None),
        (None, "dateOp", "label", "amount"),
        (None, datetime(2026, 1, 30), "DISTRIBUTION", 1000.0),
        (None, datetime(2026, 4, 30), "DISTRIBUTION", 1200.5),
        (None, None, None, None),
        (None, datetime(2020, 1, 1), "after the table", 1.0),
    ]
    staged = parse_scpi_table(rows)
    assert staged.rows == [
        (date(2026, 1, 30), Decimal("1000.0")),
        (date(2026, 4, 30), Decimal("1200.5")),
    ]

    def fetch(symbol: str):
        assert symbol == "EURCHF=X"
        return History(symbol, "CHF", ((date(2026, 1, 30), Decimal("0.95")),))

    converted = convert(staged, "EUR", fetch, (Decimal("0.90"), date(2026, 12, 1)), "test")
    assert [(r.receipt_date, r.chf_minor, r.fx_rate) for r in converted.receipts] == [
        (date(2026, 1, 30), 950_00, Decimal("0.95")),
        (date(2026, 4, 30), 1080_45, Decimal("0.90")),  # no April rate: the stored one
    ]
    assert "1 distribution(s) valued at the stored rate" in converted.issues[0][1]
    assert parse_scpi_table([(None, "x")]).errors


def test_statement_balances() -> None:
    slip = parse_payslip(payslip_text())
    month = PeriodInputs(
        payslip_count=1,
        gross_minor=slip.gross_minor,
        social_excl_pension_minor=slip.social_excl_pension_minor,
        tax_minor=slip.tax_minor,
        pension_minor=slip.pension_minor,
        equity_minor=slip.equity_minor,
        net_pay_minor=slip.net_pay_minor,
        scpi_minor=900_00,
        other_income_minor=50_00,
        spending=(("Groceries", 800_00), ("Rent", 1500_00)),
        loan_interest_insurance_minor=300_00,
        loan_principal_minor=400_00,
        net_buys_minor=1000_00,
    )
    s = statement(month)
    # After-tax income: net pay 3'316 + pension 500 + equity 560 + SCPI 900 + other 50 = 5'326
    assert s.after_tax_income_minor == 5326_00
    assert s.spending_minor == 2600_00  # 800 + 1'500 + 300 loan interest and insurance
    assert s.saved_minor == 2726_00
    # Left in cash: 4'266 cash income - 2'600 spending - 1'000 buys - 400 principal
    assert s.left_in_cash_minor == 266_00
    saved = [line.amount_minor for line in s.lines if line.section == "saved" and not line.total]
    assert sum(saved) == s.saved_minor  # the saved section adds up
    assert s.saving_rate is not None and round(s.saving_rate, 4) == Decimal("0.5118")
    labels = [line.label for line in s.lines]
    assert labels.index("Rent") < labels.index("Groceries")  # largest spending first

    year = add([month, month])
    assert year.gross_minor == 16000_00 and dict(year.spending)["Rent"] == 3000_00
    assert statement(PeriodInputs()).saving_rate is None


def test_import_payslip_and_scpi_cli(tmp_path: Path, capsys, monkeypatch) -> None:
    from openpyxl import Workbook

    from money_man import cli
    from money_man.services import cash_flow_months, cash_flow_view

    db = tmp_path / "m.sqlite3"
    pdf = tmp_path / "slip.pdf"
    pdf.write_bytes(b"%PDF")
    monkeypatch.setattr(cli, "read_payslip", lambda path: parse_payslip(payslip_text()))
    assert cli.import_payslips([str(pdf), "--database", str(db)]) == 0
    out = capsys.readouterr().out
    assert "2026-06" in out and "3'316.00" in out and "Sample" not in out
    assert cli.import_payslips([str(pdf), "--database", str(db), "--commit"]) == 0
    assert "1 payslip(s) written." in capsys.readouterr().out

    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "snapshots"
    sheet["U1"], sheet["V1"], sheet["W1"] = "dateOp", "label", "amount"
    sheet["U2"], sheet["V2"], sheet["W2"] = datetime(2026, 6, 30), "DISTRIBUTION", 1000
    path = tmp_path / "wb.xlsx"
    book.save(path)

    def fetch(symbol: str):
        return History(symbol, "CHF", ((date(2026, 6, 30), Decimal("0.9")),))

    assert cli.import_scpi_income([str(path), "--database", str(db), "--commit"], fetch) == 0
    assert "1 distribution(s) added; 0 already stored." in capsys.readouterr().out
    assert cli.import_scpi_income([str(path), "--database", str(db), "--commit"], fetch) == 0
    assert "0 distribution(s) added; 1 already stored." in capsys.readouterr().out

    with Database(db) as database:
        repo = Repository(database)
        assert cash_flow_months(repo) == ["2026-06"]
        view = cash_flow_view(repo, "2026-06")
        assert view.month_inputs.scpi_minor == 900_00 and view.year_months == 6
        assert view.month_statement.after_tax_income_minor == 3316_00 + 500_00 + 560_00 + 900_00
        assert view.year_inputs.payslip_count == 1
        # Money in without a category (e.g. a card repayment) is not income.
        card = repo.create_account("Card", AccountSide.LIABILITY, "credit_card", "X")
        repo.connection.execute(
            "INSERT INTO transactions(id, account_id, transaction_date, amount_minor, "
            "direction, description, fingerprint) VALUES "
            "('t1', ?, '2026-06-05', 50000, 'inflow', 'REPAYMENT', 'f1')",
            (card,),
        )
        inputs = cash_flow_view(repo, "2026-06").month_inputs
        assert (inputs.other_income_minor, inputs.uncategorized_inflow_minor) == (0, 500_00)


def test_month_inputs_use_trades_and_the_loan(tmp_path: Path) -> None:
    from money_man.engine.loan import LoanTerms
    from money_man.engine.real_estate import Loan
    from money_man.services import month_inputs

    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        fund = repo.create_account("Fund", AccountSide.ASSET, "investment", "X")
        debt = repo.create_account("Loan", AccountSide.LIABILITY, "loan", "X")
        repo.save_position(fund, "BBB", Decimal(1), 100_00, "Equity")
        [position] = repo.list_positions()
        repo.buy_units(position.id, Decimal(2), 250_00, date(2026, 6, 10))
        repo.sell_units(position.id, Decimal(1), 90_00, date(2026, 6, 20))
        terms = LoanTerms(Decimal(12000), Decimal("0.12"), 12, 0, date(2026, 1, 1), Decimal(5))
        repo.save_loan(Loan(debt, "CHF", terms))
        inputs = month_inputs(repo, "2026-06")
        assert inputs.net_buys_minor == 160_00
        # Month 6 of a 12-month annuity of 12'000 at 1 % a month: 1'066.19 paid.
        assert inputs.loan_interest_insurance_minor + inputs.loan_principal_minor == 1066_19 + 5_00
        assert inputs.loan_interest_insurance_minor > 5_00


def test_scpi_income_entered_by_hand() -> None:
    from money_man.data.income_import import stage_receipt
    from money_man.data.market_prices import History

    june = History("EURCHF=X", "CHF", ((date(2026, 6, 30), Decimal("0.93")),))
    staged = stage_receipt(date(2026, 6, 28), Decimal("1000"), "EUR", None, lambda s: june, None)
    assert staged.receipts[0].chf_minor == 930_00 and not staged.issues

    stored = (Decimal("0.95"), date(2026, 5, 31))
    later = stage_receipt(date(2026, 7, 2), Decimal("100"), "EUR", None, lambda s: june, stored)
    assert later.receipts[0].chf_minor == 95_00 and "stored rate" in later.issues[0][1]

    typed = stage_receipt(date(2026, 7, 2), Decimal("100"), "EUR", Decimal("0.9"), None, None)
    assert (typed.receipts[0].chf_minor, typed.issues) == (90_00, [])
    with pytest.raises(ValueError, match="type the rate"):
        stage_receipt(date(2026, 7, 2), Decimal("100"), "EUR", None, lambda s: None, None)
