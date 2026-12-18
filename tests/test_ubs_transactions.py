from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from money_man.data.database import Database
from money_man.data.flow_store import FlowImport
from money_man.data.repository import Repository
from money_man.data.ubs_transactions_import import (
    DISTRIBUTION,
    MONEY_IN,
    MONEY_OUT,
    OTHER,
    parse_ubs_transactions,
)
from money_man.engine.year_on_year import AccountYear, check_year
from money_man.models.account import AccountSide
from money_man.services.year_check import year_check

HEADER = (
    "Valuation date;Banking relationship;Portfolio;Product;Trade date;Trade time;Booking;"
    "Value date;Description 1;Description 2;Description 3;Valor;ISIN;Ccy.;Number/Amt.;Ccy.;"
    "Trans. price;Exchange rate;Valuation currency;Trans. value;Accrued interest;"
    "Realized P/L in %;Realized P/L;Order no.;External reference;Asset class;"
    "Sub-asset class;Instrument category"
)
PORTFOLIO = "0000 00000000 0001"


def row(trade: str, booked: str, what: str, isin: str, ccy: str, number: str, price: str) -> str:
    return (
        f"31.12.2026;0000 00000000;{PORTFOLIO};X.S1;{trade};;{booked};{booked};{what};"
        f"Fund {isin[-2:]};;1;{isin};{ccy};{number};CHF;{price};;CHF;0;;;;;R{trade};"
        "Equities;Common stock;Pooled vehicles"
    )


EXPORT = "\n".join(
    [
        "\ufeff" + HEADER,
        row(
            "21.01.2026",
            "26.01.2026",
            "Purchase from issue",
            "LU0000000001",
            "",
            "0.406",
            "199.729064",
        ),
        row(
            "21.01.2026",
            "23.01.2026",
            "Purchase from issue",
            "CH0000000002",
            "",
            "0.931",
            "122.352309",
        ),
        row(
            "11.03.2026",
            "13.03.2026",
            "Dividend without Bank Declaration",
            "CH0000000002",
            "CHF",
            "4.4",
            "",
        ),
        row("02.06.2026", "04.06.2026", "Sale", "LU0000000001", "", "0.1", "200"),
        row("03.06.2026", "03.06.2026", "Custody fee", "", "CHF", "1.5", ""),
        "Transaction list: All transactions from 01.12.2025 to 18.12.2026;;;;;;",
        "",
    ]
)


def test_the_transaction_list_is_read() -> None:
    export = parse_ubs_transactions(EXPORT)
    assert export.errors == [] and export.period == (date(2025, 12, 1), date(2026, 12, 18))
    [portfolio] = export.portfolios
    assert portfolio.short == "0001"
    kinds = [t.kind for t in portfolio.transactions]
    assert kinds == [MONEY_IN, MONEY_IN, DISTRIBUTION, MONEY_OUT, OTHER]
    first = portfolio.transactions[0]
    assert first.amount_minor == 81_09 and first.units == Decimal("0.406")  # units x price
    assert first.booked == date(2026, 1, 26)
    assert portfolio.money_in_minor == 81_09 + 113_91 and portfolio.money_out_minor == 20_00
    assert portfolio.distributions_minor == 4_40  # the amount itself, not units x price
    assert len(export.warnings) == 1 and "Custody fee" in export.warnings[0]
    assert parse_ubs_transactions("Banking relationship;x\n").errors


def test_check_year_by_account() -> None:
    start, end = date(2025, 12, 19), date(2026, 12, 18)
    covered = [(date(2025, 12, 1), date(2026, 12, 18))]
    fund = AccountYear(
        "f",
        "Fund",
        "investment",
        {start: 69_00, end: 2339_59},
        [(date(2025, 12, 16), 68_85), (date(2026, 1, 5), 2371_26)],
        covered,
    )
    cash = AccountYear("c", "Cash", "cash", {start: 1000_00, end: 5000_00}, [], [])
    pension = AccountYear("p", "Pension", "retirement", {start: 10_00, end: 20_00}, [], [])
    gone = AccountYear("g", "Gone", "investment", {}, [], [])
    check = check_year([fund, cash, pension, gone], start, end)
    [account] = check.accounts
    assert account.money_in_minor == 2371_26 and account.market_minor == -100_67
    assert check.unchecked == ("Pension",) and not check.complete
    late = check_year([fund], date(2025, 11, 19), end)  # the flows start after the window
    assert late.accounts == () and late.unchecked == ("Fund",)
    assert check_year([fund], start, end).complete


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        yield Repository(database)


def test_flows_are_stored_and_check_the_split(repo: Repository) -> None:
    fund = repo.create_account("Fund", AccountSide.ASSET, "investment", "Investment Accounts")
    repo.set_balance(date(2025, 12, 19), fund, 1000_00)
    repo.set_balance(date(2026, 12, 18), fund, 1200_00)
    export = parse_ubs_transactions(EXPORT)
    assert export.period is not None
    _, written, _ = repo.commit_ubs_transactions(
        "t.csv", [FlowImport(fund, export.portfolios[0], export.period)]
    )
    assert written == 5
    assert repo.ubs_portfolio_account(PORTFOLIO) == fund
    flows = repo.account_flows()
    assert sum(f.flow_minor for f in flows) == 81_09 + 113_91 - 20_00
    assert [f.flow_date for f in flows][0] == date(2026, 1, 23)  # the booking date
    # Importing the same period again replaces its flows.
    repo.commit_ubs_transactions("t.csv", [FlowImport(fund, export.portfolios[0], export.period)])
    assert len(repo.account_flows()) == 5 and len(repo.flow_periods()) == 2
    check = year_check(repo, repo.entry_rows())(date(2025, 12, 19), date(2026, 12, 18))
    [account] = check.accounts
    assert account.market_minor == 200_00 - (81_09 + 113_91 - 20_00) and check.complete


def test_the_app_trades_are_corrected_to_the_bank(repo: Repository) -> None:
    from money_man.engine.trade_check import check_trades
    from money_man.services.ubs_transactions import trade_check

    fund = repo.create_account("Fund", AccountSide.ASSET, "investment", "Investment Accounts")
    repo.save_position(fund, "LU0000000001", Decimal("10"), 1000_00, "Stocks", name="Fund 01")
    repo.save_position(fund, "CH0000000002", Decimal("10"), 1000_00, "Stocks", name="Fund 02")
    positions = {p.instrument_id: p.id for p in repo.list_positions(fund)}
    repo.buy_units(positions["LU0000000001"], Decimal("0.406"), 81_50, date(2026, 1, 22))
    repo.buy_units(positions["CH0000000002"], Decimal("0.4"), 50_00, date(2026, 3, 15))
    held = {p.instrument_id: (p.quantity, p.cost_basis_minor) for p in repo.list_positions(fund)}
    export = parse_ubs_transactions(EXPORT)
    assert export.period is not None
    portfolio = export.portfolios[0]

    check = trade_check(repo, fund, portfolio, export.period)
    assert len(check.matched) == 1 and len(check.differing) == 1  # 81.50 typed, 81.09 paid
    assert [b.cash_minor for b in check.missing] == [113_91, -20_00]
    assert [r.cash_minor for r in check.extra] == [50_00]
    assert check.bank_minor == 81_09 + 113_91 - 20_00 and check.recorded_minor == 131_50

    item = FlowImport(
        fund,
        portfolio,
        export.period,
        record=check.missing,
        fix=[(r.id, b) for b, r in check.differing],
        remove=[r.id for r in check.extra],
    )
    _, _, corrected = repo.commit_ubs_transactions("t.csv", [item])
    assert corrected == 4
    trades = repo.list_trades(fund)
    assert sorted(t.cash_minor for t in trades) == [-20_00, 81_09, 113_91]
    assert [t.imported for t in trades if t.cash_minor != 81_09] == [True, True]
    after = {p.instrument_id: (p.quantity, p.cost_basis_minor) for p in repo.list_positions(fund)}
    assert after == held  # positions are the positions export's business
    again = trade_check(repo, fund, portfolio, export.period)
    assert not again.missing and not again.extra and not again.differing
    # Undoing a trade from the list only deletes it.
    repo.undo_trade(next(t.id for t in trades if t.imported))
    assert {p.instrument_id: p.quantity for p in repo.list_positions(fund)} == {
        k: v[0] for k, v in held.items()
    }
    assert check_trades([], []).bank_minor == 0
