from datetime import date, timedelta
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
from money_man.engine.trade_check import BankTrade, RecordedTrade, check_trades
from money_man.engine.year_on_year import AccountYear, YearCheck, check_year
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
    other = AccountYear("o", "Other fund", "investment", {start: 10_00, end: 20_00}, [], [])
    check = check_year([fund, cash, pension, gone, other], start, end)
    account, recorded = check.accounts  # the pension: from what the app records
    assert account.money_in_minor == 2371_26 and account.market_minor == -100_67
    assert recorded.name == "Pension" and recorded.market_minor == 10_00
    assert check.unchecked == ("Other fund",) and not check.complete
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


def test_a_trade_too_recent_for_the_list_still_counts(repo: Repository) -> None:
    from money_man.models.month import Month
    from money_man.services.cash_flow import month_inputs

    fund = repo.create_account("Fund", AccountSide.ASSET, "investment", "Investment Accounts")
    export = parse_ubs_transactions(EXPORT)
    assert export.period is not None
    repo.commit_ubs_transactions("t.csv", [FlowImport(fund, export.portfolios[0], export.period)])
    end = export.period[1]
    month = Month.of(end)
    before = month_inputs(repo, month).net_buys_minor

    def sell(day: date, minor: int) -> None:
        with repo.connection:
            repo.connection.execute("INSERT OR IGNORE INTO instruments(id, name) VALUES ('X', 'X')")
            repo.connection.execute(
                "INSERT INTO investment_trades(id, account_id, instrument_id, trade_date, units, "
                "cash_minor, cost_basis_change_minor) VALUES (?, ?, 'X', ?, '-1', ?, 0)",
                (str(day), fund, day.isoformat(), -minor),
            )

    sell(end, 400_00)  # sold the day the list was downloaded: not in it yet
    assert month_inputs(repo, month).net_buys_minor == before - 400_00
    sell(end - timedelta(days=6), 70_00)  # the list would have it: the bank is right
    assert month_inputs(repo, month).net_buys_minor == before - 400_00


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


def test_a_sale_typed_at_another_price_is_corrected_not_doubled(repo: Repository) -> None:
    fund = repo.create_account("Fund", AccountSide.ASSET, "investment", "Investment Accounts")
    cash = repo.create_account("Current", AccountSide.ASSET, "cash", "Cash")
    repo.save_position(fund, "F", Decimal("100"), 1000_00, "Stocks", name="Fund")
    held = repo.list_positions(fund)[0]
    repo.sell_units(held.id, Decimal("32"), 400_00, date(2026, 12, 18), cash)
    [typed] = repo.list_trades(fund)
    bank = BankTrade(date(2026, 12, 18), "F", -415_00, Decimal("-32"), "sale")
    recorded = RecordedTrade(typed.id, typed.trade_date, "F", typed.cash_minor, typed.units)
    check = check_trades([bank], [recorded], date(2026, 12, 18))
    assert not check.missing and not check.pending and len(check.differing) == 1

    export = parse_ubs_transactions(EXPORT)
    assert export.period is not None
    item = FlowImport(fund, export.portfolios[0], export.period, fix=[(typed.id, bank)])
    repo.commit_ubs_transactions("t.csv", [item])
    assert [t.cash_minor for t in repo.list_trades(fund)] == [-415_00]
    assert [t.amount_minor for t in repo.list_transfers()] == [415_00]
    assert repo.list_positions(fund)[0].quantity == Decimal("68")
    repo.undo_trade(typed.id)
    after = repo.list_positions(fund)[0]
    assert (after.quantity, after.cost_basis_minor) == (Decimal("100"), 1000_00)


def test_a_fund_sold_before_the_positions_export_is_added(repo: Repository) -> None:
    from money_man.services.ubs_transactions import trade_check

    fund = repo.create_account("Fund", AccountSide.ASSET, "investment", "Investment Accounts")
    export = parse_ubs_transactions(EXPORT)
    assert export.period is not None
    portfolio = export.portfolios[0]
    check = trade_check(repo, fund, portfolio, export.period)
    unknown = [b for b in check.missing if b.instrument_id is None]
    assert unknown and all(b.isin and b.name for b in unknown)

    item = FlowImport(fund, portfolio, export.period, record=check.missing)
    _, _, corrected = repo.commit_ubs_transactions("t.csv", [item])
    assert corrected == len(check.missing)
    assert {t.instrument_id for t in repo.list_trades(fund)} >= {b.isin for b in unknown}
    assert repo.list_positions(fund) == []  # instruments only, no position
    again = trade_check(repo, fund, portfolio, export.period)
    assert not again.missing and not again.extra


def test_accounts_without_a_list_are_checked_with_the_app_records() -> None:
    from money_man.engine.year_on_year import NOTHING_RECORDED, AccountYear, check_year

    s, e = date(2025, 12, 19), date(2026, 12, 18)
    accounts = [
        AccountYear(
            "p3",
            "Pillar 3a",
            "retirement",
            {s: 1000_00, e: 1500_00},
            (),
            (),
            [(date(2026, 1, 25), 400_00, "standing orders"), (date(2025, 1, 25), 400_00, "x")],
        ),
        AccountYear("re", "Crowdfunding", "real_estate", {s: 400_00, e: 0}, (), ()),
        AccountYear("inv", "Fund", "investment", {s: 100_00, e: 120_00}, (), ()),
    ]
    check = check_year(accounts, s, e)
    by = {a.account_id: a for a in check.accounts}
    assert by["p3"].money_in_minor == 400_00 and by["p3"].source == "standing orders"
    assert by["p3"].market_minor == 100_00
    assert by["re"].source == NOTHING_RECORDED and by["re"].market_minor == -400_00
    assert check.unchecked == ("Fund",)  # investment accounts still need their list


def test_an_account_marked_as_a_loss_is_apart_from_the_market(repo: Repository) -> None:
    from money_man.engine.year_on_year import AccountYear, check_year
    from money_man.services.year_check import loss_accounts, set_loss_account

    s, e = date(2025, 12, 19), date(2026, 12, 18)
    lent = AccountYear("w", "Crowdfunding", "real_estate", {s: 400_00, e: 0}, (), (), (), True)
    fund = AccountYear("p", "Pension", "retirement", {s: 100_00, e: 150_00}, (), ())
    check = check_year([lent, fund], s, e)
    assert check.market_minor == 50_00 and check.loss_minor == -400_00
    set_loss_account(repo, "w", True)
    assert loss_accounts(repo) == {"w"}
    set_loss_account(repo, "w", False)
    assert loss_accounts(repo) == set() and repo.get_setting("year_check.loss_accounts") is None


def test_trades_are_netted_per_day() -> None:
    from money_man.engine.portfolio import Trade, trades_by_day

    def trade(day: int, cash: int) -> Trade:
        return Trade(
            str(day * 1000 + cash), "a", "F", date(2026, 5, day), Decimal(cash), cash, cash
        )

    days = trades_by_day(
        [trade(11, -488_00), trade(3, 25_00), trade(11, -775_00), trade(11, 12_00)]
    )
    assert [d.day.day for d in days] == [3, 11]
    may = days[1]
    assert (may.bought_minor, may.sold_minor, may.net_minor) == (12_00, 1263_00, -1251_00)
    assert len(may.trades) == 3


def test_the_preview_nets_missing_trades_per_day() -> None:
    from money_man.engine.trade_check import BankTrade
    from money_man.ui.ubs_transactions_dialog import _per_day

    day = date(2026, 5, 11)
    lines = _per_day(
        [
            BankTrade(day, "A", -488_00, Decimal("-2"), ""),
            BankTrade(day, "B", -775_00, Decimal("-3"), ""),
            BankTrade(date(2026, 3, 1), "A", 25_00, Decimal("0.2"), ""),
        ]
    )
    assert lines == [
        "01.03.2026  1 trade  in 25.00  net +25.00",
        "11.05.2026  2 trades  out 1'263.00  net -1'263.00",
    ]


def test_a_recent_trade_the_bank_has_not_booked_is_kept() -> None:
    from money_man.engine.trade_check import RecordedTrade, check_trades

    end = date(2026, 12, 18)
    sale = RecordedTrade("s", date(2026, 12, 18), "F", -4035_84)
    old = RecordedTrade("o", date(2026, 6, 1), "F", 100_00)
    check = check_trades([], [sale, old], end)
    assert check.pending == [sale] and check.extra == [old]
    assert check.recorded_minor == -3935_84
    assert check_trades([], [sale]).extra == [sale]  # without the list's end: as before


def test_dollar_amounts_and_average_prices_are_read_in_francs() -> None:
    def line(what: str, ccy: str, number: str, price_ccy: str, price: str, rate: str) -> str:
        return (
            f"17.12.2026;0000 00000000;{PORTFOLIO};X.S1;13.08.2026; Various;17.08.2026;"
            f"17.08.2026;{what};Fund;;1;US0000000001;{ccy};{number};{price_ccy};{price};{rate};"
            "CHF;0;;;;;R1;Equities;Common stock;Pooled vehicles"
        )

    text = "\n".join(
        [
            HEADER,
            line("Stock Market Spot Purchase", "", "280", "USD", "46.38 a", "0.82086"),
            line("Stock Market Spot Purchase", "", "145", "CHF", "34.41 a", ""),
            line("Dividend fund foreign", "USD", "106.93", "", "", "0.79585"),
            line("Stock Market Spot Purchase", "", "1", "USD", "10", ""),
            "Transaction list: All transactions from 01.05.2025 to 18.12.2026;;",
        ]
    )
    export = parse_ubs_transactions(text)
    bought, chf, dividend = export.portfolios[0].transactions
    assert (bought.units, bought.amount_minor) == (Decimal(280), 10660_02)  # USD x rate
    assert (chf.units, chf.amount_minor) == (Decimal(145), 4989_45)
    assert dividend.kind == DISTRIBUTION and dividend.amount_minor == 85_10
    assert export.errors == ["Line 5: an amount in USD without a rate."]


def test_a_list_ending_a_few_days_short_is_completed_by_the_trades() -> None:
    start, end = date(2025, 12, 19), date(2026, 12, 19)
    values = {start: 1000_00, end: 1400_00}
    flows = [(date(2026, 6, 1), 200_00)]
    periods = [(date(2025, 1, 1), date(2026, 12, 18))]  # exported the day before
    trades = [(date(2026, 6, 1), 200_00), (date(2026, 12, 19), 100_00)]  # one after the list
    fund = AccountYear("f", "Fund", "investment", values, flows, periods, trades=trades)
    [checked] = check_year([fund], start, end).accounts
    assert checked.money_in_minor == 300_00  # the list's 200 + the trade of 19.12
    assert (checked.market_minor, checked.source) == (100_00, "transaction list + trades")

    def window_to(day: date) -> YearCheck:
        before = date(day.year - 1, day.month, day.day)
        periods = [(date(2025, 1, 1), date(2026, 12, 18))]  # the list of 18.12.2026
        values = {before: 1000_00, day: 1400_00}
        fund = AccountYear("f", "Fund", "investment", values, flows, periods, trades=trades)
        return check_year([fund], before, day)

    # imported yearly: it checks the windows up to 18.12.2027, not the one after
    assert window_to(date(2027, 12, 18)).complete
    late = window_to(date(2027, 12, 19))
    assert late.unchecked == ("Fund",) and not late.accounts


def test_a_recent_trade_the_bank_has_not_booked_counts_in_the_year() -> None:
    start, end = date(2025, 12, 19), date(2026, 12, 18)
    values = {start: 1000_00, end: 700_00}
    flows = [(date(2026, 12, 15), 50_00)]  # a buy of 12.12, booked on 15.12
    trades = [(date(2026, 12, 12), 50_00), (date(2026, 12, 18), -400_00)]  # the sale: unbooked
    fund = AccountYear("f", "Fund", "investment", values, flows, [(start, end)], trades=trades)
    [checked] = check_year([fund], start, end).accounts
    assert checked.money_in_minor == -350_00  # 50 bought (once), 400 taken out
    assert checked.market_minor == 50_00 and checked.source == "transaction list + trades"


def test_the_cash_flow_statement_counts_the_list_where_it_covers_the_month(
    repo: Repository,
) -> None:
    from money_man.models.month import Month
    from money_man.services.cash_flow import month_inputs

    fund = repo.create_account("Fund", AccountSide.ASSET, "investment", "Investment Accounts")
    repo.save_position(fund, "LU0000000001", Decimal("10"), 1000_00, "Stocks", name="Fund 01")
    position = repo.list_positions(fund)[0].id
    repo.buy_units(position, Decimal("1"), 300_00, date(2025, 11, 10))  # before the list
    repo.buy_units(position, Decimal("1"), 50_00, date(2026, 1, 22))  # the list has 81.09
    export = parse_ubs_transactions(EXPORT)
    assert export.period is not None
    repo.commit_ubs_transactions("t.csv", [FlowImport(fund, export.portfolios[0], export.period)])

    def buys(month: str) -> int:
        return month_inputs(repo, Month.parse(month)).net_buys_minor

    assert buys("2025-11") == 300_00  # no list: the trade
    assert buys("2026-01") == 81_09 + 113_91  # the list's money in, not the trade typed
    assert buys("2026-06") == -20_00  # a sale; the custody fee is not a buy
