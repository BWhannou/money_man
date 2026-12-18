"""The UBS positions export, its import, allocation rules and purchases by rule (invented
data)."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from money_man.checklist import DONE, TODO, month_checklist
from money_man.data.database import Database
from money_man.data.portfolio_store import CASH_ID
from money_man.data.repository import RefusedChangeError, Repository
from money_man.data.ubs_positions_import import parse_ubs_positions
from money_man.engine.portfolio import split_by_rule
from money_man.models.account import AccountSide
from money_man.models.month import Month
from money_man.services.investments import account_portfolios
from money_man.services.ubs_export import (
    SymbolCache,
    classes_of,
    preview_portfolio,
    symbols_of,
)

HEAD_CASH = (
    "Banking relationship;Portfolio;Group of products;Product;Ccy.;Number/Amt.;"
    "Intraday number/amount;Valor;ISIN;Cost price;Buy exchange rate;Sector;Rating;"
    "Description;Description 1;Description 2;Description 3;Description 4;Description 5;"
    "Lending value;Intraday lending value;Lending value ratio;Intraday lending value ratio;"
    "IBAN;Category;Interest;Date;Duration;Market value;% of market value;Accrued interest;"
    "% of accrued interest;;;"
)
HEAD = (
    "Banking relationship;Portfolio;Group of products;Product;Ccy.;Number/Amt.;"
    "Intraday number/amount;Valor;ISIN;Cost price;Buy exchange rate;Sector;Rating;"
    "Description;Description 1;Description 2;Description 3;Description 4;Description 5;"
    "Lending value;Intraday lending value;Lending value ratio;Intraday lending value ratio;"
    "Duration;Cost value;Market price;Date;Unrealized P/L;Market value;% of market value;"
    "Accrued interest;% of accrued interest;;;"
)


def security(portfolio: str, ccy: str, units: str, isin: str, name: str, cost: str,
             price: str, value: str) -> str:  # fmt: skip
    cells = ["0001 00000001", portfolio, "Equities - Equity investments", "P", ccy, units, "",
             "1", isin, "1", "1", "All sectors", "", name, name] + [""] * 9  # fmt: skip
    cells += [cost, price, "16.12.2026", "1%", value, "50", "", "", "", ""]
    return ";".join(cells)


def cash_line(portfolio: str, amount: str) -> str:
    cells = ["0001 00000001", portfolio, "Liquidity - Accounts", "C", "CHF", amount, "", "", "",
             "", "1", "", "", "Fund account", "Fund account"] + [""] * 9  # fmt: skip
    cells += ["Fund account", "0.05", "", "", "0", "0.00", "", "", "", ""]
    return ";".join(cells)


POT = "0001 00000001 0005"
HOUSE = "0001 00000001 9999"
EXPORT = "\n".join(
    [
        "﻿" + HEAD_CASH,
        cash_line(POT, "0.47"),
        HEAD,
        security(POT, "CHF", "0.700", "CH0000000001", "Passive Fund", "91", "125.90", "88"),
        security(POT, "CHF", "2", "IE0000000002", "World UCITS ETF", "7", "3.50", "7"),
        security(HOUSE, "USD", "10", "US0000000003", "Total World ETF", "1200", "140", "1220"),
        security(HOUSE, "CHF", "5", "LU0000000004", "Swiss Index ETF", "150", "34.50", "173"),
        "",
        "Exchange rates;;;",
        "USD/CHF;0.871950;CHF/USD;1.146855;;",
        "",
        "Portfolio number: 0001 00000001 9999;;;",
        "Valued in: CHF;;;",
        "Export created on: 17.12.2026 21:34;;;",
        "Number of positions: 4;;;",
    ]
)
D = date(2026, 12, 16)


def test_the_export_is_read_per_portfolio() -> None:
    export = parse_ubs_positions(EXPORT)
    assert export.errors == []
    assert export.created == date(2026, 12, 17)
    pot, house = export.portfolios
    assert (pot.short, pot.cash_minor, len(pot.holdings)) == ("0005", 47, 2)
    assert pot.holdings[0].units == Decimal("0.700")
    assert pot.holdings[0].chf_price == Decimal("125.90")
    world = house.holdings[0]
    assert (world.currency, world.cost_minor, world.value_minor) == ("USD", 1200_00, 1220_00)
    assert world.chf_price == Decimal("122.073000")  # 140 USD x 0.87195
    assert house.as_of == D


def test_other_files_are_refused() -> None:
    assert parse_ubs_positions("Date;Amount\n").errors


def test_split_by_rule_gives_each_fund_its_share() -> None:
    rule = [
        ("A", Decimal("0.3"), Decimal("125.90"), False),
        ("B", Decimal("0.7"), Decimal("174.38"), False),
    ]
    parts, cash = split_by_rule(100_00, rule)
    assert [(p.instrument_id, p.cost_minor, p.units) for p in parts] == [
        ("A", 30_00, Decimal("0.238")),
        ("B", 70_00, Decimal("0.401")),
    ]
    assert cash == 0


def test_whole_units_leave_cash() -> None:
    rule = [
        ("ETF", Decimal("0.5"), Decimal("3.50"), True),
        ("F", Decimal("0.5"), Decimal(10), False),
    ]
    parts, cash = split_by_rule(10_00, rule)
    assert parts[0].units == 1 and parts[0].cost_minor == 3_50
    assert cash == 1_50


def test_a_rule_must_add_up_to_100_percent() -> None:
    with pytest.raises(ValueError, match="100 %"):
        split_by_rule(100_00, [("A", Decimal("0.5"), Decimal(1), False)])


@pytest.fixture
def repo(tmp_path: Path):
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        repository = Repository(database)
        ids = {
            "pot": repository.create_account("Pot", AccountSide.ASSET, "investment", "Bank"),
            "house": repository.create_account("House", AccountSide.ASSET, "investment", "Bank"),
            "cash": repository.create_account("Current", AccountSide.ASSET, "cash", "Bank"),
        }
        # House already holds two ETFs under their tickers, and a fund since sold.
        repository.upsert_instrument("VT", "Vanguard Total World", "ETF", "USD")
        repository.set_quote_symbol("VT", "VT")
        repository.save_position(ids["house"], "VT", Decimal(10), 1000_00, "Global stocks")
        repository.upsert_instrument("SWISS", "Swiss ETF", "ETF", "CHF")
        repository.save_position(
            ids["house"], "SWISS", Decimal(5), 140_00, "Swiss stocks", Decimal("0.2")
        )
        repository.save_position(ids["house"], "OLD", Decimal(3), 30_00, "Real Estate")
        yield repository, ids


def fake_search(isin: str) -> str | None:
    return {"US0000000003": "VT", "CH0000000001": "0P0000TEST.SW"}.get(isin)


def import_all(repository: Repository, ids: dict) -> list:
    export = parse_ubs_positions(EXPORT)
    symbols = SymbolCache(fake_search)
    accounts = {"0005": ids["pot"], "9999": ids["house"]}
    previews = [
        preview_portfolio(repository, p, accounts[p.short], symbols) for p in export.portfolios
    ]
    imports = [(p.account_id, p.portfolio, p.instrument_map) for p in previews]
    repository.commit_ubs_export(
        "positions.csv", imports, symbols_of(previews), classes_of(previews)
    )
    return previews


def test_holdings_match_known_instruments(repo) -> None:
    repository, ids = repo
    export = parse_ubs_positions(EXPORT)
    preview = preview_portfolio(
        repository, export.portfolios[1], ids["house"], SymbolCache(fake_search)
    )
    how = {m.holding.isin: (m.instrument_id, m.how) for m in preview.matches}
    assert how["US0000000003"] == ("VT", "Yahoo symbol")
    assert how["LU0000000004"] == ("SWISS", "same units")  # not found on Yahoo
    assert [p.instrument_id for p in preview.dropped] == ["OLD"]


def test_the_import_sets_units_and_cost(repo) -> None:
    repository, ids = repo
    import_all(repository, ids)
    house = {p.instrument_id: p for p in repository.list_positions(ids["house"])}
    assert house["VT"].cost_basis_minor == 1200_00  # UBS's cost replaces the app's
    assert house["SWISS"].target_weight == Decimal("0.2")  # the rule is kept
    assert house["OLD"].quantity == 0
    pot = {p.instrument_id: p for p in repository.list_positions(ids["pot"])}
    assert pot["CH0000000001"].quantity == Decimal("0.700")
    assert pot["CH0000000001"].price == Decimal("125.90")
    assert pot[CASH_ID].quantity == Decimal("0.47") and pot[CASH_ID].price == 1
    keys = {i: (isin, symbol) for i, isin, symbol in repository.instrument_keys()}
    assert keys["CH0000000001"] == ("CH0000000001", "0P0000TEST.SW")
    assert keys["VT"] == ("US0000000003", "VT")
    assert repository.ubs_export_dates() == {ids["pot"]: D, ids["house"]: D}
    assert repository.ubs_portfolio_account(POT) == ids["pot"]
    assert CASH_ID not in {i.id for i in repository.price_instruments()}


def test_a_second_import_finds_the_instruments_by_isin(repo) -> None:
    repository, ids = repo
    import_all(repository, ids)
    previews = import_all(repository, ids)
    assert {m.how for p in previews for m in p.matches} == {"ISIN"}


def test_a_rule_must_add_up(repo) -> None:
    repository, ids = repo
    with pytest.raises(RefusedChangeError, match="90.00 %"):
        repository.set_rule(ids["house"], {"VT": Decimal("0.5"), "SWISS": Decimal("0.4")})


def test_investing_by_the_rule_buys_units_and_keeps_the_rest_as_cash(repo) -> None:
    repository, ids = repo
    import_all(repository, ids)
    pot = ids["pot"]
    repository.set_rule(pot, {"CH0000000001": Decimal("0.6"), "IE0000000002": Decimal("0.4")})
    bought, cash = repository.invest_by_rule(pot, 100_00, date(2026, 12, 17), ids["cash"])
    assert bought == [
        ("CH0000000001", Decimal("0.476"), 60_00),
        ("IE0000000002", Decimal(11), 38_50),  # an ETF: whole units at CHF 3.50
    ]
    assert cash == 1_50
    held = {p.instrument_id: p.quantity for p in repository.list_positions(pot)}
    assert held == {
        "CH0000000001": Decimal("1.176"),
        "IE0000000002": Decimal(13),
        CASH_ID: Decimal("1.97"),
    }
    paid = repository.connection.execute(
        "SELECT SUM(amount_minor) FROM transfers WHERE from_account_id = ?", (ids["cash"],)
    ).fetchone()[0]
    assert paid == 100_00
    value = {p.account_id: p.value_minor for p in account_portfolios(repository)}[pot]
    assert value == round(Decimal("1.176") * Decimal("125.90") * 100) + 13 * 3_50 + 1_97


def test_december_asks_for_this_years_export(repo) -> None:
    repository, ids = repo
    assert "ubs_export" not in {s.key for s in month_checklist(repository, Month(2026, 12), D)}
    import_all(repository, ids)
    steps = {s.key: s for s in month_checklist(repository, Month(2026, 12), D)}
    assert steps["ubs_export"].status == DONE
    later = {s.key: s for s in month_checklist(repository, Month(2027, 12), date(2027, 12, 5))}
    assert later["ubs_export"].status == TODO and "Pot" in later["ubs_export"].detail
    assert "ubs_export" not in {s.key for s in month_checklist(repository, Month(2027, 11), D)}


def test_fund_mix_splits_a_fund_and_costs_follow_value(repo) -> None:
    from money_man.services.structure import fund_costs, look_through

    repository, ids = repo
    repository.upsert_instrument("MIX", "Mixed fund", "Fund", "CHF", Decimal("0.01"))
    repository.set_price("MIX", date(2026, 12, 15), Decimal(100))
    repository.save_position(ids["pot"], "MIX", Decimal(10), 900_00, "Global stocks")
    day = date(2026, 12, 1)
    with pytest.raises(RefusedChangeError, match="add up to 90.00 %"):
        repository.set_instrument_mix("MIX", [("Swiss stocks", Decimal("0.9"))], day)
    with pytest.raises(RefusedChangeError, match="its own asset class"):
        repository.set_instrument_mix(
            "MIX", [("Cash", Decimal("0.5")), ("cash", Decimal("0.5"))], day
        )
    parts = [
        ("Swiss stocks", Decimal("0.3833")),
        ("Global stocks", Decimal("0.5949")),
        ("Cash", Decimal("0.0218")),
    ]
    repository.set_instrument_mix("MIX", parts, day)
    mix = repository.instrument_mixes()["MIX"]
    assert mix.as_of == day and mix.parts[0] == ("Global stocks", Decimal("0.5949"))

    held = [p for p in repository.list_positions(ids["pot"]) if p.instrument_id == "MIX"]
    split = dict(look_through(held, repository.instrument_mixes())[ids["pot"]])
    assert split == {"Global stocks": 594_90, "Swiss stocks": 383_30, "Cash": 21_80}

    costs = fund_costs(held, {ids["pot"]: "Pot"})
    assert costs.yearly_minor == 10_00 and costs.ratio == Decimal("0.01")
    assert costs.accounts[0].name == "Pot" and costs.unknown == []

    repository.set_instrument_mix("MIX", [], day)  # cleared: counted whole again
    assert "MIX" not in repository.instrument_mixes()
