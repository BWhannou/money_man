"""Price fetching with a fake Yahoo: symbol choice, CHF conversion, storage. Invented data."""

from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from money_man.cli import fetch_prices
from money_man.data.database import Database
from money_man.data.market_prices import InstrumentRef, Quote, stage_prices
from money_man.data.repository import Repository
from money_man.models.account import AccountSide

DAY = date(2026, 12, 14)
QUOTES = {
    "AAA": Quote("AAA", "Unrelated US penny stock", "USD", Decimal("2.03"), DAY),
    "AAA.SW": Quote("AAA.SW", "Sample Nuclear UCITS ETF", "CHF", Decimal("32.50"), DAY),
    "BBB": Quote("BBB", "Sample World ETF", "USD", Decimal("100"), DAY),
    "CCC.L": Quote("CCC.L", "Sample London ETF", "GBp", Decimal("2500"), DAY),
    "USDCHF=X": Quote("USDCHF=X", "USD/CHF", "CHF", Decimal("0.85"), DAY),
    "GBPCHF=X": Quote("GBPCHF=X", "GBP/CHF", "CHF", Decimal("1.10"), DAY),
    "EURCHF=X": Quote("EURCHF=X", "EUR/CHF", "CHF", Decimal("0.93"), DAY),
}
asked: list[str] = []


def fake(symbol: str) -> Quote | None:
    asked.append(symbol)
    return QUOTES.get(symbol)


def ref(instrument_id: str, kind: str = "ETF", symbol: str | None = None, previous=None):
    return InstrumentRef(instrument_id, instrument_id, kind, symbol, previous, None)


def test_stage_prices_prefers_six_and_converts_to_chf() -> None:
    fetched = stage_prices(
        [
            ref("AAA"),
            ref("BBB", previous=Decimal("60")),
            ref("CCC", symbol="CCC.L"),
            ref("EURCHF", "FX"),
            ref("ZZZ"),
        ],
        fake,
    )
    prices = {u.instrument.id: (u.quote.symbol, u.chf_price) for u in fetched.updates}
    assert prices == {
        "AAA": ("AAA.SW", Decimal("32.500000")),  # the SIX listing, not the bare US ticker
        "BBB": ("BBB", Decimal("85.000000")),  # 100 USD x 0.85
        "CCC": ("CCC.L", Decimal("27.500000")),  # 2500 pence = 25 GBP x 1.10
        "EURCHF": ("EURCHF=X", Decimal("0.930000")),
    }
    assert [(i.id, tried) for i, tried in fetched.missing] == [("ZZZ", ["ZZZ.SW", "ZZZ"])]
    assert fetched.warnings() == [
        "BBB: +41.7% since None; check that BBB (Sample World ETF) is the right listing."
    ]
    assert asked.count("USDCHF=X") == 1  # one rate per currency


def test_fetch_prices_cli_saves_prices_and_symbols(tmp_path: Path, capsys) -> None:
    db = tmp_path / "m.sqlite3"
    with Database(db) as database:
        database.migrate()
        repo = Repository(database)
        account = repo.create_account("Fund", AccountSide.ASSET, "investment", "X")
        repo.save_position(account, "AAA", Decimal(10), 30000, "Equity")
        repo.save_position(account, "BBB", Decimal(2), 15000, "Equity")
        repo.save_position(account, "OLD", Decimal(0), 0, "Equity")  # sold: not priced
        repo.upsert_instrument("EURCHF", "EUR/CHF", "FX", "CHF")
        assert [i.id for i in repo.price_instruments()] == ["AAA", "BBB", "EURCHF"]

    assert fetch_prices(["--database", str(db)], fetch=fake) == 0
    out = capsys.readouterr().out
    assert "AAA.SW" in out and "Sample Nuclear UCITS ETF" in out and "Preview only" in out
    assert fetch_prices(["--database", str(db), "--commit"], fetch=fake) == 0
    assert "3 price(s) saved." in capsys.readouterr().out
    with Database(db) as database:
        repo = Repository(database)
        assert repo.latest_price("BBB") == (Decimal("85.000000"), DAY)
        assert repo.latest_price("EURCHF") == (Decimal("0.930000"), DAY)
        assert {i.id: i.quote_symbol for i in repo.price_instruments()} == {
            "AAA": "AAA.SW",
            "BBB": "BBB",
            "EURCHF": "EURCHF=X",
        }

    # A correction is saved and used from then on.
    assert fetch_prices(["--database", str(db), "--symbol", "AAA=AAA"], fetch=fake) == 0
    assert "Unrelated US penny stock" in capsys.readouterr().out


def test_fetch_prices_without_network(tmp_path: Path, capsys) -> None:
    db = tmp_path / "m.sqlite3"
    with Database(db) as database:
        database.migrate()
        repo = Repository(database)
        account = repo.create_account("Fund", AccountSide.ASSET, "investment", "X")
        repo.save_position(account, "AAA", Decimal(10), 30000, "Equity")
    assert fetch_prices(["--database", str(db)], fetch=lambda symbol: None) == 1
    assert "Nothing found" in capsys.readouterr().err


def test_buy_and_sell_units_record_trades(tmp_path: Path) -> None:
    import pytest

    from money_man.data.repository import RefusedChangeError

    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        # Set by the migration with SQLite's date('now'), which is in UTC.
        assert repo.trades_tracked_from() == datetime.now(UTC).date()
        account = repo.create_account("Fund", AccountSide.ASSET, "investment", "X")
        repo.save_position(account, "BBB", Decimal(10), 1000_00, "Equity")
        [position] = repo.list_positions()

        repo.buy_units(position.id, Decimal(5), 600_00, date(2027, 1, 10))  # 15, cost 1'600
        removed = repo.sell_units(position.id, Decimal(3), 400_00, date(2027, 2, 1))
        assert removed == 320_00  # 1'600 x 3/15
        [position] = repo.list_positions()
        assert (position.quantity, position.cost_basis_minor) == (Decimal(12), 1280_00)
        trades = repo.list_trades(account)
        assert [(t.trade_date, t.units, t.cash_minor) for t in trades] == [
            (date(2027, 1, 10), Decimal(5), 600_00),
            (date(2027, 2, 1), Decimal(-3), -400_00),
        ]
        with pytest.raises(RefusedChangeError, match="Only 12 BBB held"):
            repo.sell_units(position.id, Decimal(13), 0)
        with pytest.raises(RefusedChangeError):
            repo.buy_units(position.id, Decimal(0), 100)

        # Undo restores units and cost basis exactly, then deletes the trade.
        repo.undo_trade(trades[1].id)
        [position] = repo.list_positions()
        assert (position.quantity, position.cost_basis_minor) == (Decimal(15), 1600_00)
        assert len(repo.list_trades()) == 1
        repo.sell_units(position.id, Decimal(15), 2000_00)
        with pytest.raises(RefusedChangeError, match="later trades"):
            repo.undo_trade(trades[0].id)  # the 5 bought are already sold


def test_split_period_separates_money_from_value() -> None:
    from money_man.engine.portfolio import Trade, split_period

    trades = [
        Trade("1", "A", "BBB", date(2027, 1, 1), Decimal(1), 900_00, 900_00),  # start day: out
        Trade("2", "A", "BBB", date(2027, 2, 15), Decimal(5), 1000_00, 1000_00),
        Trade("3", "A", "BBB", date(2027, 3, 31), Decimal(-1), -200_00, -150_00),
    ]
    split = split_period(date(2027, 1, 1), date(2027, 3, 31), 10000_00, 11300_00, trades)
    assert (split.bought_minor, split.sold_minor, split.net_flow_minor) == (1000_00, 200_00, 800_00)
    assert split.value_change_minor == 500_00  # 1'300 change - 800 net money in
    # 10'000 + 1'000 x 44/89 (days left) + (-200) x 0 = 10'494.38
    assert split.weighted_capital_minor == 10494_38
    assert split.value_return is not None and round(split.value_return, 4) == Decimal("0.0476")


def test_fetched_price_keeps_its_quote_currency(tmp_path: Path) -> None:
    from money_man.ui.investments_page import quoted_price

    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        account = repo.create_account("Fund", AccountSide.ASSET, "investment", "X")
        repo.save_position(account, "BBB", Decimal(2), 15000, "Equity")
        repo.save_position(account, "AAA", Decimal(1), 3000, "Equity")
        repo.commit_prices(stage_prices(repo.price_instruments(), fake).updates)
        positions = {p.instrument_id: p for p in repo.list_positions()}
        assert quoted_price(positions["BBB"]) == "100.00 USD"
        assert positions["BBB"].price == Decimal("85.000000")
        assert quoted_price(positions["AAA"]) == "32.50 CHF"


def test_month_ends_and_history_in_chf() -> None:
    from money_man.data.market_prices import History, month_ends

    daily = [
        (date(2026, 1, 30), Decimal(10)),
        (date(2026, 1, 29), Decimal(9)),
        (date(2026, 2, 27), Decimal(11)),
    ]
    assert month_ends(daily) == ((date(2026, 1, 30), Decimal(10)), (date(2026, 2, 27), Decimal(11)))

    histories = {
        "BBB": History(
            "BBB", "USD", ((date(2026, 1, 30), Decimal(100)), (date(2026, 2, 27), Decimal(110)))
        ),
        "USDCHF=X": History(
            "USDCHF=X",
            "CHF",
            ((date(2026, 1, 30), Decimal("0.9")), (date(2026, 2, 26), Decimal("0.8"))),
        ),
        "AAA.SW": History("AAA.SW", "CHF", ((date(2026, 2, 27), Decimal(30)),)),
    }
    from money_man.data.market_prices import stage_history

    fetched = stage_history(
        [ref("BBB"), ref("AAA"), ref("EURCHF", "FX"), ref("ZZZ")], histories.get
    )
    assert [(p.instrument_id, p.day, p.chf_price, p.currency) for p in fetched.prices] == [
        ("BBB", date(2026, 1, 30), Decimal("90.000000"), "USD"),
        ("BBB", date(2026, 2, 27), Decimal("88.000000"), "USD"),  # February's rate
        ("AAA", date(2026, 2, 27), Decimal("30.000000"), "CHF"),
    ]
    assert [i.id for i, _ in fetched.missing] == ["ZZZ"]


def test_backtest_values_todays_units_from_the_latest_start() -> None:
    from money_man.engine.portfolio import backtest

    history = {
        "OLD": [
            (date(2025, 11, 28), Decimal(10)),
            (date(2025, 12, 31), Decimal(11)),
            (date(2026, 1, 30), Decimal(12)),
            (date(2026, 1, 15), Decimal(99)),  # not the month's last price
        ],
        "NEW": [(date(2025, 12, 31), Decimal(5)), (date(2026, 1, 29), Decimal(6))],
        "SOLD": [],
    }
    history["OLD"].sort()
    result = backtest({"OLD": Decimal(10), "NEW": Decimal(2), "SOLD": Decimal(0)}, history)
    assert result.points == ((date(2025, 12, 31), 120_00), (date(2026, 1, 30), 132_00))
    assert result.limited_by == "NEW"
    assert backtest({"OLD": Decimal(1), "NONE": Decimal(1)}, history).points == ()


def test_history_is_stored_without_replacing_prices(tmp_path: Path) -> None:
    from money_man.data.market_prices import HistoryPrice

    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        repo.upsert_instrument("BBB", "B")
        repo.set_price("BBB", DAY, Decimal(85), "yahoo")
        added = repo.commit_price_history(
            [
                HistoryPrice("BBB", date(2026, 11, 30), Decimal(80), Decimal(94), "USD"),
                HistoryPrice("BBB", DAY, Decimal(1), Decimal(1), "USD"),
            ]
        )
        assert added == 1
        assert repo.price_history(["BBB"]) == {
            "BBB": [(date(2026, 11, 30), Decimal(80)), (DAY, Decimal(85))]
        }
        assert repo.latest_price("BBB") == (Decimal(85), DAY)


def test_trade_records_its_transfer(tmp_path: Path) -> None:
    with Database(tmp_path / "m.sqlite3") as database:
        database.migrate()
        repo = Repository(database)
        fund = repo.create_account("Fund", AccountSide.ASSET, "investment", "X")
        bank = repo.create_account("Bank", AccountSide.ASSET, "cash", "X")
        repo.save_position(fund, "BBB", Decimal(10), 1000_00, "Equity")
        [position] = repo.list_positions()

        repo.buy_units(position.id, Decimal(2), 250_00, date(2027, 1, 10), paid_from=bank)
        repo.sell_units(position.id, Decimal(1), 130_00, date(2027, 1, 20), paid_into=bank)
        moves = [
            (t.transfer_date, t.from_account_id, t.to_account_id, t.amount_minor, t.note)
            for t in repo.list_transfers()
        ]
        assert moves == [
            (date(2027, 1, 10), bank, fund, 250_00, "Buy of 2 BBB"),
            (date(2027, 1, 20), fund, bank, 130_00, "Sale of 1 BBB"),
        ]
        repo.undo_trade(repo.list_trades()[-1].id)  # the sale and its transfer go
        assert [t.amount_minor for t in repo.list_transfers()] == [250_00]


def test_flows_split_valuation_change_once_trades_are_tracked() -> None:
    from money_man.data.repository import AccountRecord, EntryRow
    from money_man.engine.cash_flow import estimate_flows
    from money_man.models.account import AccountSide

    def acct(i: str, kind: str) -> AccountRecord:
        return AccountRecord(i, i, AccountSide.ASSET, kind, "G", 0, True, None, None)

    accounts = [acct("fund", "investment"), acct("cash", "cash")]
    rows = [
        EntryRow(date(2026, 1, 31), "fund", "fund", AccountSide.ASSET, "G", 0, 1000_00),
        EntryRow(date(2026, 1, 31), "cash", "cash", AccountSide.ASSET, "G", 0, 5000_00),
        EntryRow(date(2026, 2, 28), "fund", "fund", AccountSide.ASSET, "G", 0, 1700_00),
        EntryRow(date(2026, 2, 28), "cash", "cash", AccountSide.ASSET, "G", 0, 4500_00),
    ]
    from money_man.data.repository import TransferRow

    transfers = [TransferRow("t", date(2026, 2, 10), "cash", "fund", 500_00, None)]
    outside = [("fund", date(2026, 2, 15), 100_00)]
    flows = {
        f.account_id: f
        for f in estimate_flows(rows, transfers, accounts, {"fund": date(2026, 1, 1)}, outside)
    }
    fund = flows["fund"]
    assert (fund.valuation_change_minor, fund.external_flow_minor) == (100_00, 100_00)
    assert fund.confidence == "medium"
    untracked = estimate_flows(rows, transfers, accounts)
    assert next(f for f in untracked if f.account_id == "fund").valuation_change_minor == 0
