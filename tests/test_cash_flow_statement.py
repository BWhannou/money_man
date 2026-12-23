"""Payslips, SCPI income and the cash flow statement. All data is invented."""

import re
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
from money_man.models.month import Month

M = Month.parse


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


def test_payslip_recalls_bonus_plan_and_advance_are_counted() -> None:
    # "*" lines correct an earlier month: added to the line above. "Plan bonus" is pension.
    text = payslip_text()
    text = re.sub(
        r"( +)(Charges sociales\s+)924\.00-\n",
        lambda m: (
            f"{m[1]}Plan bonus   100.00-\n{m[1]}{m[2]}1'024.00-\n{m[1]}*  Charges sociales   9.00\n"
        ),
        text,
    )
    text = re.sub(
        r"( +)(Indemnit\S+s et retenues\s+3'760\.00-\n)",
        lambda m: f"{m[1]}{m[2]}{m[1]}*  Indemnit\ufffds et retenues   40.00\n",
        text,
    )
    assert "Plan bonus" in text and "*  Indemnit" in text
    recalled = parse_payslip(text.replace("3'316.00", "3'265.00"))
    assert recalled.errors == []
    assert (recalled.social_minor, recalled.pension_minor) == (1015_00, 600_00)
    assert recalled.net_pay_minor == 3265_00

    # A final payslip pays only what the advance left: the month's pay adds the advance back.
    text = payslip_text()
    final_text = re.sub(
        r"(Net \S payer\s+)3'316\.00", r"Acompte   3'300.00\n          \g<1>16.00", text
    )
    assert "Acompte" in final_text
    final = parse_payslip(final_text)
    assert final.errors == [] and final.net_pay_minor == 3316_00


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
    # Investment: pension 500 + equity 560 + buys 1'000 + loan principal 400
    assert s.investment_minor == 2460_00
    # Saving, kept in cash: 4'266 cash income - 2'600 spending - 1'000 buys - 400 principal
    assert s.saving_minor == 266_00
    assert s.spending_minor + s.saving_minor + s.investment_minor == s.after_tax_income_minor
    for section, total in (
        ("spending", s.spending_minor),
        ("saving", s.saving_minor),
        ("investment", s.investment_minor),
    ):
        parts = [
            line.amount_minor for line in s.lines if line.section == section and not line.total
        ]
        if section == "spending":  # categories fold under their line: count the lines
            parts = [
                line.amount_minor
                for line in s.lines
                if line.section == section and not line.total and not line.detail
            ]
        assert sum(parts) == total  # each section adds up, all three positive
    assert s.saving_rate is not None and round(s.saving_rate, 4) == Decimal("0.0499")
    assert s.rate("investment") is not None and round(s.rate("investment"), 4) == Decimal("0.4619")
    assert s.spending_rate is not None and round(s.spending_rate, 4) == Decimal("0.4882")
    labels = [line.label for line in s.lines]
    assert labels.index("Rent") < labels.index("Groceries")  # largest spending first

    year = add([month, month])
    assert year.gross_minor == 16000_00 and dict(year.spending)["Rent"] == 3000_00
    assert statement(PeriodInputs()).saving_rate is None


def test_employer_money_is_income_and_investment() -> None:
    base = PeriodInputs(payslip_count=1, net_pay_minor=6000_00, spending=(("Food", 2000_00),))
    more = PeriodInputs(
        payslip_count=1,
        net_pay_minor=6000_00,
        spending=(("Food", 2000_00),),
        employer_pension_minor=517_50,
        vested_minor=3000_00,
    )
    a, b = statement(base), statement(more)
    assert b.after_tax_income_minor == a.after_tax_income_minor + 3517_50
    assert b.investment_minor == a.investment_minor + 3517_50
    assert b.saving_minor == a.saving_minor == 4000_00  # never passes through cash
    lines = {(line.section, line.label): line.amount_minor for line in b.lines}
    assert lines[("income", "Employer pension contribution")] == 517_50
    assert lines[("investment", "Matching shares vested")] == 3000_00
    assert add([more, more]).vested_minor == 6000_00


def test_standing_orders_follow_their_account() -> None:
    s = statement(
        PeriodInputs(net_pay_minor=5000_00, fixed_saving_minor=300_00, fixed_investing_minor=600_00)
    )
    assert s.saving_minor == 5000_00 - 600_00  # into a savings account: still saving
    assert s.investment_minor == 600_00
    lines = {line.label: line.amount_minor for line in s.lines}
    assert lines["Standing orders into savings accounts"] == 300_00
    assert lines["Kept in cash (the rest)"] == 4100_00


def test_import_payslip_and_scpi_cli(tmp_path: Path, capsys, monkeypatch) -> None:
    from openpyxl import Workbook

    from money_man import cli
    from money_man.services.cash_flow import cash_flow_months, cash_flow_view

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
        assert cash_flow_months(repo) == [M("2026-06")]
        view = cash_flow_view(repo, M("2026-06"))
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
        inputs = cash_flow_view(repo, M("2026-06")).month_inputs
        assert (inputs.other_income_minor, inputs.uncategorized_inflow_minor) == (0, 500_00)


def test_month_inputs_use_trades_and_the_loan(tmp_path: Path) -> None:
    from money_man.engine.loan import LoanTerms
    from money_man.engine.real_estate import Loan
    from money_man.services.cash_flow import month_inputs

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
        inputs = month_inputs(repo, M("2026-06"))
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


def test_vested_shares_are_income_and_unvested_ones_contingent(tmp_path: Path) -> None:
    from test_equity_analysis import export_text

    from money_man.data.equity_import import parse_portfolio_details
    from money_man.services.cash_flow import (
        cash_flow_view,
        granted_shares,
        month_inputs,
        unvested_shares,
        vested_shares,
    )

    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        shares = repo.create_account("Employer shares", AccountSide.ASSET, "employee_equity", "X")
        repo.commit_equity_plan(shares, parse_portfolio_details(export_text()))
        repo.set_price("UBSG", date(2026, 2, 27), Decimal("25"), "yahoo")
        # 12 shares delivered on 1 March 2026, at the price on or before that day.
        assert vested_shares(repo) == [(date(2026, 3, 1), 300_00)]
        assert month_inputs(repo, M("2026-03")).vested_minor == 300_00
        assert month_inputs(repo, M("2026-04")).vested_minor == 0
        # 6.667 + 0.180 notional shares still to vest on 1 March 2028, at the latest 30.00.
        found = unvested_shares(repo, date(2026, 12, 31))
        assert found is not None and found.first_vest == date(2028, 3, 1)
        assert found.gross_minor == 205_41 and 0 < found.net_minor < found.gross_minor
        view = cash_flow_view(repo, M("2026-12"))
        assert view.unvested == found
        assert view.year_statement.investment_minor >= 300_00  # the vesting counts in the year
        # A dividend equivalent of 0.180 granted on 23 April 2026, at that day's price (25).
        april = granted_shares(repo, [M("2026-04")])
        assert april.quantity == Decimal("0.180") and april.vest_dates == (date(2028, 3, 1),)
        assert 0 < april.net_minor < 4_50  # 0.18 x 25, less the tax withheld in shares
        assert granted_shares(repo, [M("2026-05")]).quantity == 0
        assert view.granted_year == april and view.granted_month == granted_shares(repo, [])
        # Without a daily price before the vest, the monthly close of the month before counts,
        # not a later daily price.
        repo.connection.execute("DELETE FROM prices WHERE instrument_id = 'UBSG'")
        repo.set_price("UBSG", date(2026, 10, 25), Decimal("40"), "portal")
        repo.replace_market_history(
            "UBSG price",
            [("2026-01", Decimal("22")), ("2026-02", Decimal("24"))],
            "yahoo",
            date(2026, 12, 1),
        )
        assert vested_shares(repo) == [(date(2026, 3, 1), 288_00)]  # 12 x 24


def test_spending_through_revolut_and_wise_is_estimated(tmp_path: Path) -> None:
    from test_statement_import import UBS_ACCOUNT

    from money_man.data.statement_import import (
        INFLOW,
        OUTFLOW,
        Statement,
        StatementRow,
        parse_statement_text,
    )
    from money_man.engine.loan import LoanTerms
    from money_man.engine.real_estate import Loan
    from money_man.services.cash_flow import month_inputs

    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        cash = repo.create_account("UBS current", AccountSide.ASSET, "cash", "X")
        card = repo.create_account("UBS card", AccountSide.LIABILITY, "credit_card", "X")
        debt = repo.create_account("Loan", AccountSide.LIABILITY, "loan", "X")
        terms = LoanTerms(Decimal(12000), Decimal("0.12"), 12, 0, date(2026, 1, 1), Decimal(5))
        repo.save_loan(Loan(debt, "CHF", terms))
        top_up = StatementRow(date(2026, 6, 5), 400_00, OUTFLOW, "Top-up Revolut", excluded=True)
        refund = StatementRow(date(2026, 6, 6), 30_00, INFLOW, "Refund")
        cards = Statement("card.csv", "ubs_card", [top_up, refund])
        cards.covered = (date(2026, 6, 1), date(2026, 6, 30))
        repo.commit_statement(card, cards)
        assert month_inputs(repo, M("2026-06")).trips_minor == 0  # no current account yet
        repo.commit_statement(cash, parse_statement_text(UBS_ACCOUNT, "transactions.csv"))
        june = month_inputs(repo, M("2026-06"))
        loan = june.loan_interest_insurance_minor + june.loan_principal_minor
        # 400 topped up + 1'100 sent to Wise - 250 back - the loan + no SCPI.
        assert june.trips_minor == 400_00 + 1100_00 - 250_00 - loan
        assert (
            statement(june).spending_minor == june.trips_minor + june.loan_interest_insurance_minor
        )
        assert month_inputs(repo, M("2026-07")).trips_minor == 0  # not covered by the file


def test_a_month_covered_by_two_statements_together_counts() -> None:
    from money_man.services.trips import covered

    two = [(date(2026, 1, 10), date(2026, 3, 18)), (date(2025, 11, 5), date(2026, 1, 30))]
    assert covered(two, date(2026, 1, 1), date(2026, 1, 31))
    assert not covered(two, date(2026, 3, 1), date(2026, 3, 31))
    assert not covered([(date(2026, 2, 2), date(2026, 3, 31))], date(2026, 2, 1), date(2026, 2, 28))
