"""Statement parsers, on invented rows in each supported layout (never real exports)."""

from datetime import date, datetime
from pathlib import Path

import pytest
from openpyxl import Workbook

from money_man.data.database import Database
from money_man.data.repository import Repository
from money_man.data.revolut_import import parse_revolut
from money_man.data.statement_import import (
    INFLOW,
    OUTFLOW,
    UnknownStatementError,
    parse_statement_text,
    parse_ubs_account_pdf,
    read_statement,
)
from money_man.models.account import AccountSide

SWISSCARD = (
    "﻿Transaction date,Description,Merchant,Card number,Currency,Amount,"
    "Foreign Currency,Amount in foreign currency,Debit/Credit,Status,Merchant Category,"
    "Registered Category\n"
    '03.02.2026,"CAFE DU LAC, GENÃˆVE",Cafe du Lac,1111 22** **** 3333,CHF,12.5,,,Debit,'
    'Posted,Food and Drink,"EATING PLACES, RESTAURANTS"\n'
    "02.02.2026,MARKET 12,Market,1111 22** **** 3333,CHF,40,,,Debit,Posted,Groceries,"
    "GROCERY STORES\n"
    "01.02.2026,YOUR PAYMENT - THANK YOU,,,CHF,-300.00,,,Credit,Posted,,\n"
    "01.02.2026,HOTEL ABROAD,Hotel,1111 22** **** 3333,CHF,99,EUR,95,Debit,Pending,Travel,\n"
)

UBS_CARD = (
    "sep=;\n"
    "Numéro de compte;Numéro de carte;Titulaire de compte/carte;Date d'achat;"
    "Texte comptable;Secteur;Montant;Monnaie originale;Cours;Monnaie;Débit;Crédit;Ecriture\n"
    "0000 0000 0000;4000 00XX XXXX 0000;JANE SAMPLE;05.02.2026;Bakery Corner       Lausanne"
    "     CHE;Boulangerie;8.40;CHF;;CHF;8.40;;06.02.2026\n"
    "0000 0000 0000;;JANE SAMPLE;04.02.2026;VOTRE PAIEMENT QR;;500.0;CHF;;CHF;;500.0;"
    "05.02.2026\n"
    ";;;;;;;;;;;;\n"
    "0000 0000 0000;;;;Total des écritures de carte;;;;;CHF;508.40;500.00;\n"
)

REVOLUT_HEADER = [
    "Type",
    "Product",
    "Started Date",
    "Completed Date",
    "Description",
    "Amount",
    "Fee",
    "Currency",
    "State",
    "Balance",
]


def revolut_rows() -> list[list]:
    t = datetime(2026, 2, 3, 10, 0, 0)
    return [
        ["CARD_PAYMENT", "Current", t, t, "Bookshop", -25.5, 0, "CHF", "COMPLETED", 74.5],
        ["CARD_PAYMENT", "Current", t, t, "Bookshop", -25.5, 0, "CHF", "COMPLETED", 49.0],
        ["TRANSFER", "Current", t, t, "To friend", -10, 1.0, "CHF", "COMPLETED", 38.0],
        ["EXCHANGE", "Current", t, t, "Exchanged to CHF", 50, 0, "CHF", "COMPLETED", 88.0],
        ["CARD_PAYMENT", "Current", t, None, "Pending shop", -5, 0, "CHF", "PENDING", None],
        ["TRANSFER", "Current", t, t, "Euro thing", -20, 0, "EUR", "COMPLETED", 10.0],
        ["TRANSFER", "Savings", t, t, "To pocket", -30, 0, "CHF", "COMPLETED", 0.0],
    ]


def test_swisscard() -> None:
    statement = parse_statement_text(SWISSCARD, "sc.csv")

    assert statement.source_format == "swisscard"
    assert [(r.transaction_date, r.amount_minor, r.direction) for r in statement.rows] == [
        (date(2026, 2, 3), 1250, OUTFLOW),
        (date(2026, 2, 2), 4000, OUTFLOW),
        (date(2026, 2, 1), 30000, INFLOW),
    ]
    first = statement.rows[0]
    assert first.description == "CAFE DU LAC, GENÈVE"  # mojibake repaired
    assert first.counterparty == "Cafe du Lac"
    assert first.source_category == "EATING PLACES, RESTAURANTS"
    assert statement.period == (date(2026, 2, 1), date(2026, 2, 3))
    assert [i.severity for i in statement.issues] == ["info"]  # the pending row
    assert not statement.errors


def test_swisscard_in_french_reads_the_same_rows() -> None:
    header, body = SWISSCARD.split("\n", 1)
    assert header
    french = (
        "Date transaction,Description,Commerçant,Numéro de carte,Monnaie,Montant,"
        "Monnaie étrangère,Montant étranger,Débit/Crédit,Statut,Catégorie de commerçant,"
        "Catégorie enregistrée\n"
        + body.replace(",Debit,", ",Débit,")
        .replace(",Credit,", ",Crédit,")
        .replace("Posted", "Comptabilisée")
        .replace("Pending", "En suspens")
    )

    statement = parse_statement_text(french, "sc.csv")

    assert statement.source_format == "swisscard"
    assert statement.rows == parse_statement_text(SWISSCARD, "sc.csv").rows
    assert [i.severity for i in statement.issues] == ["info"]  # the pending row


def test_ubs_card_skips_identity_columns_and_total_row(tmp_path: Path) -> None:
    path = tmp_path / "transactions.csv"
    path.write_bytes(UBS_CARD.encode("cp1252"))

    statement = read_statement(path)

    assert statement.source_format == "ubs_card"
    assert [(r.amount_minor, r.direction) for r in statement.rows] == [
        (840, OUTFLOW),
        (50000, INFLOW),
    ]
    assert statement.rows[0].counterparty == "Bakery Corner"
    assert statement.rows[0].source_category == "Boulangerie"
    text = repr(statement)
    assert "JANE SAMPLE" not in text and "4000 00XX" not in text


def test_revolut_xlsx(tmp_path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.append(REVOLUT_HEADER)
    for row in revolut_rows():
        sheet.append(row)
    path = tmp_path / "account-statement.xlsx"
    workbook.save(path)

    statement = read_statement(path)

    assert statement.products == ("Current", "Savings")
    assert statement.product == "Current"
    assert [(r.description, r.signed_minor, r.excluded) for r in statement.rows] == [
        ("Bookshop", -2550, False),
        ("Bookshop", -2550, False),  # identical rows are both kept
        ("To friend", -1000, False),
        ("Fee: To friend", -100, False),
    ]
    messages = " ".join(i.message for i in statement.issues)
    assert "1 row(s) in EUR skipped" in messages  # no exchange, so no rate
    assert "PENDING" in messages and "Savings" in messages
    assert "1 exchange(s) without the other side" in messages


def test_revolut_other_product() -> None:
    header = REVOLUT_HEADER
    records = [dict(zip(header, row, strict=True)) for row in revolut_rows()]

    statement = parse_revolut([("a.csv", records)], product="Savings")

    assert [(r.signed_minor, r.excluded) for r in statement.rows] == [(-3000, True)]


def test_unknown_layout_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "other.csv"
    path.write_text("a,b,c\n1,2,3\n", encoding="utf-8")
    with pytest.raises(UnknownStatementError):
        read_statement(path)


def test_bad_amount_is_an_error() -> None:
    text = SWISSCARD.replace(",12.5,", ",twelve,")
    statement = parse_statement_text(text)
    assert len(statement.errors) == 1


def test_ubs_card_in_english_skips_a_purchase_not_booked_yet() -> None:
    header = (
        "Account number;Card number;Account/Cardholder;Purchase date;Booking text;Sector;"
        "Amount;Original currency;Rate;Currency;Debit;Credit;Booked"
    )
    text = "\n".join(
        [
            "sep=;",
            header,
            "0000 0000 0000;4000 00XX XXXX 0000;JANE SAMPLE;18.12.2026;Shop  Paris  FRA;"
            "Money orders;3000.0;CHF;;CHF;;;",
            "0000 0000 0000;4000 00XX XXXX 0000;JANE SAMPLE;13.12.2026;Bakery  Bern  CHE;"
            "Bakeries;14.95;CHF;;CHF;14.95;;14.12.2026",
            "0000 0000 0000;4000 00XX XXXX 0000;JANE SAMPLE;30.11.2026;TWINT  *Digitec Galaxu"
            "   ZUrich       CHE;Department stores;47.9;CHF;;CHF;47.9;;01.12.2026",
            "0000 0000 0000;4000 00XX XXXX 0000;JANE SAMPLE;10.12.2026;TWINT  *Sent to Y.?."
            "     079***0000   CHE;Banks;47.5;CHF;;CHF;47.5;;11.12.2026",
            "0000 0000 0000;;JANE SAMPLE;20.11.2026;YOUR QR PAYMENT;;481.8;CHF;;CHF;;481.8;"
            "23.11.2026",
            ";;;;Total card bookings;;;;;CHF;14.95;481.8;466.85",
        ]
    )
    statement = parse_statement_text(text, "transactions.csv")
    assert statement.source_format == "ubs_card"
    assert [(r.amount_minor, r.direction) for r in statement.rows] == [
        (1495, OUTFLOW),
        (4790, OUTFLOW),
        (4750, OUTFLOW),
        (48180, INFLOW),
    ]
    assert [r.counterparty for r in statement.rows[1:3]] == ["Digitec Galaxu", "TWINT sent"]
    assert "079" not in repr(statement.rows[2].counterparty)
    assert not statement.errors
    assert [i.message for i in statement.issues] == [
        "1 purchase(s) not booked yet skipped: a later export will have them."
    ]


UBS_ACCOUNT = "\n".join(
    [
        "\ufeffAccount number:;0000 00000000.40;",
        "IBAN:;CH00 0000 0000 0000 0000 0;",
        "From:;2026-05-01;",
        "Until:;2026-06-30;",
        "Opening balance:;100.00;",
        "",
        "Trade date;Trade time;Booking date;Value date;Currency;Debit;Credit;Individual amount;"
        "Balance;Transaction no.;Description1;Description2;Description3;Footnotes;",
        "2026-06-20;;2026-06-20;2026-06-20;CHF;-1100.00;;;10.00;T1;TransferWise Ltd;"
        "Standing order;Reason for payment: P0000;;",
        "2026-06-19;;2026-06-19;2026-06-19;CHF;;6000.00;;1110.00;T2;Example Employer AG;Salary;;;",
        "2026-06-12;;2026-06-12;2026-06-12;CHF;;250.00;;-4890.00;T3;Jane Sample;credit;"
        '"Reason for payment: Sent from Revolut; Costs: Incoming SIC-payment";;',
        "2026-06-10;;2026-06-10;2026-06-10;CHF;-1500.00;;;-5140.00;T4;Sample Landlord AG;"
        "Standing order;;;",
    ]
)


def test_wise_is_known_by_its_payment_reference(tmp_path: Path) -> None:
    named = UBS_ACCOUNT  # "TransferWise Ltd", reference P0000
    own = named.replace("TransferWise Ltd", "Sample Jane").replace(";T1;", ";T9;")
    other = own.replace("P0000", "P1111")
    path = tmp_path / "own.csv"
    path.write_text(own, encoding="utf-8")

    def wise(statement) -> list[int]:
        return [r.amount_minor for r in statement.rows if r.counterparty == "Wise"]

    assert wise(read_statement(path)) == []  # nothing has taught the reference yet
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        cash = repo.create_account("UBS current", AccountSide.ASSET, "cash", "X")
        repo.commit_statement(cash, parse_statement_text(named, "a.csv"))
        assert repo.wise_references() == {"P0000"}
        later = read_statement(path, None, repo.wise_references())
        assert wise(later) == [1100_00]
        repo.commit_statement(cash, later)
        assert repo.wise_references() == {"P0000"}  # kept by a file that teaches nothing
    assert wise(parse_statement_text(other, "b.csv", None, {"P0000"})) == []
    # In one file: the payments that name Wise teach the reference to the others.
    row = next(line for line in own.splitlines() if "Sample Jane" in line)
    both = parse_statement_text(named + "\n" + row, "c.csv")
    assert wise(both) == [1100_00, 1100_00]
    assert "P0000" not in repr(both)


UBS_ACCOUNT_PDF = """Madam
Jane Mary Sample
Sample street 1
Compte personnel UBS CHF 1,000.00
IBAN CH00 0000 0000 0000 0000 0 Current balance
Created on  02.07.2026
Account transactions
Time period: Current year and last 2 years
Booking date Description Debit Credit Value date Balance
Closing balance 1,000.00
26.06.2026 Jane Sample 75.00 26.06.2026 1,000.00
26.06.2026
credit
25.06.2026 Jane Mary Sample 40.00 25.06.2026 925.00
25.06.2026
e-banking credit
22.06.2026 A Landlord With A Long
Name
-1,500.00 22.06.2026 885.00
23.06.2026
UBS Switzerland AG
ab
20.06.2026 TransferWise Ltd -1,100.00 20.06.2026 2,385.00
20.06.2026
Standing order
12.06.2026 JANE SAMPLE 250.00 12.06.2026 3,485.00
12.06.2026
credit
Opening balance 3,235.00
Turnover -2,600.00 365.00
(5 transactions 12.06.2026 -
26.06.2026)
"""


def test_ubs_current_account_pdf() -> None:
    statement = parse_ubs_account_pdf(UBS_ACCOUNT_PDF, "Transactions.pdf")
    assert statement.source_format == "ubs_account" and not statement.errors
    assert statement.period == (date(2026, 6, 12), date(2026, 7, 2))
    assert [(r.counterparty, r.amount_minor, r.assumed) for r in statement.rows] == [
        ("Revolut", 75_00, True),
        ("Wise", 1100_00, False),
        ("Revolut", 250_00, True),
    ]
    assert all(r.excluded for r in statement.rows)
    assert "Sample" not in repr(statement) and "CH00" not in repr(statement)


def test_ubs_current_account_pdf_with_a_missing_row_is_refused() -> None:
    start = UBS_ACCOUNT_PDF.index("25.06.2026 Jane")
    end = UBS_ACCOUNT_PDF.index("22.06.2026 A Landlord")
    cut = parse_ubs_account_pdf(UBS_ACCOUNT_PDF[:start] + UBS_ACCOUNT_PDF[end:])
    assert cut.errors
    assert parse_ubs_account_pdf(UBS_ACCOUNT_PDF.replace("balance 3,235.00", "balance 1.00")).errors


def test_ubs_current_account_pdf_and_csv_do_not_duplicate(tmp_path: Path) -> None:
    csv_rows = parse_statement_text(UBS_ACCOUNT, "a.csv")  # May and June
    pdf = parse_ubs_account_pdf(UBS_ACCOUNT_PDF, "b.pdf")
    for index, (one, two) in enumerate(((csv_rows, pdf), (pdf, csv_rows))):
        with Database(tmp_path / f"{index}.sqlite3") as database:
            database.migrate()
            repo = Repository(database)
            cash = repo.create_account("UBS current", AccountSide.ASSET, "cash", "X")
            first = repo.commit_statement(cash, one)
            assert first.inserted == len(one.rows)
            # The 75.00 of 26 June: the CSV covers that day without calling it Revolut.
            assert repo.commit_statement(cash, two).inserted == 0
            assert repo.commit_statement(cash, pdf).inserted == 0


def test_ubs_current_account_keeps_only_wise_and_revolut() -> None:
    statement = parse_statement_text(UBS_ACCOUNT, "transactions.csv")
    assert statement.source_format == "ubs_account" and not statement.errors
    assert statement.period == (date(2026, 5, 1), date(2026, 6, 30))  # the file's, not the rows'
    assert [(r.counterparty, r.direction, r.amount_minor) for r in statement.rows] == [
        ("Wise", OUTFLOW, 1100_00),
        ("Revolut", INFLOW, 250_00),
    ]
    assert all(r.excluded for r in statement.rows)  # transfers: never income or spending
    assert "Sample" not in repr(statement.rows) and "CH00" not in repr(statement)
    assert "2 other row(s)" in statement.issues[-1].message
