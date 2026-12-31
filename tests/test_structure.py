"""Balance-sheet structure for the Overview charts (all figures invented)."""

from datetime import date
from decimal import Decimal

from money_man.data.repository import EntryRow
from money_man.engine.structure import (
    allocation,
    composition_history,
    liquidity,
    ratios,
    yearly_changes,
)
from money_man.models.account import AccountSide

A, L = AccountSide.ASSET, AccountSide.LIABILITY


def row(day: date, account: str, side: AccountSide, kind: str, chf: int) -> EntryRow:
    return EntryRow(day, account, account, side, "", 0, chf * 100, kind)


def history():
    d1, d2, d3 = date(2024, 6, 1), date(2024, 12, 20), date(2025, 12, 19)
    rows = []
    for day, cash, shares, house, loan, card in (
        (d1, 10_000, 5_000, 100_000, 80_000, 500),
        (d2, 12_000, 6_000, 98_000, 78_000, 0),
        (d3, 15_000, 8_000, 95_000, 75_000, 1_000),
    ):
        rows += [
            row(day, "bank", A, "cash", cash),
            row(day, "plan", A, "employee_equity", shares),
            row(day, "scpi", A, "real_estate", house),
            row(day, "loan", L, "mortgage", loan),
            row(day, "card", L, "credit_card", card),
        ]
    return composition_history(rows)


def test_composition_and_yearly_changes() -> None:
    h = history()
    latest = h[-1]
    assert latest.assets == {
        "cash": 15_000_00,
        "employee_equity": 8_000_00,
        "real_estate": 95_000_00,
    }
    assert latest.liabilities == {"loans": 75_000_00, "credit_card": 1_000_00}
    assert latest.net_worth_minor == 42_000_00
    first, second = yearly_changes(h)
    assert first.partial and (first.start, first.end) == (date(2024, 6, 1), date(2024, 12, 20))
    assert first.changes == {
        "cash": 2_000_00,
        "employee_equity": 1_000_00,
        "real_estate": -2_000_00,
        "loans": 2_000_00,  # the loan shrank: net worth up
        "credit_card": 500_00,
    }
    assert not second.partial and second.net_minor == 42_000_00 - h[1].net_worth_minor


def test_liquidity_scales_restricted_shares_to_the_balance() -> None:
    latest = history()[-1]
    # 8'000 of shares on the balance sheet; the plan values the restricted ones at 8'200.
    buckets = {
        b.key: b
        for b in liquidity(latest, [(date(2027, 3, 1), 5_000_00), (date(2028, 3, 1), 3_200_00)])
    }
    assert buckets["restricted"].amount_minor == 8_000_00
    assert sum(v for _, v in buckets["restricted"].parts) == 8_000_00
    assert buckets["days"].amount_minor == 0
    partly = {b.key: b for b in liquidity(latest, [(date(2027, 3, 1), 5_000_00)])}
    assert partly["restricted"].amount_minor == 5_000_00 and partly["days"].amount_minor == 3_000_00
    assert partly["illiquid"].amount_minor == 95_000_00 and partly["now"].amount_minor == 15_000_00


def test_allocation_looks_through_positions() -> None:
    types = {
        "bank": (A, "cash"),
        "fund": (A, "investment"),
        "pot": (A, "investment"),
        "loan": (L, "mortgage"),
    }
    balances = {"bank": 1_000_00, "fund": 10_000_00, "pot": 500_00, "loan": 9_000_00}
    lines = allocation(
        types, balances, {"fund": [("Global stocks", 8_000_00), ("Real Estate", 4_000_00)]}
    )
    by_label = {line.label: line.amount_minor for line in lines}
    # Positions worth 12'000 against a 10'000 balance: scaled down to the balance.
    assert by_label["Global stocks"] + by_label["Real estate funds"] == 10_000_00
    assert by_label["Investments not itemised"] == 500_00
    assert sum(by_label.values()) == 11_500_00
    assert lines[0].label == "Global stocks"
    families = {line.label: line.family for line in lines}
    assert families == {
        "Global stocks": "Stocks",
        "Real estate funds": "Real estate",
        "Investments not itemised": "Other",
        "Cash and savings": "Cash and savings",
    }


def test_asset_families() -> None:
    from money_man.engine.structure import asset_family

    assert asset_family("Swiss stocks") == asset_family("Emerging equities") == "Stocks"
    assert asset_family("Government bonds") == "Bonds"
    assert asset_family("Crypto") == "Other"


def test_ratios() -> None:
    latest = history()[-1]
    r = ratios(latest, liquidity(latest), 1_500_00)
    assert r.debt_to_assets == Decimal("0.6441")  # 76'000 / 118'000
    assert r.loan_to_value == Decimal("0.7895")  # 75'000 / 95'000
    assert r.liquid_months == Decimal("9.3")  # (15'000 - 1'000) / 1'500
    assert r.monthly_outflows_minor == 1_500_00
    assert r.employer_share == Decimal("0.1905")  # 8'000 / 42'000
    assert ratios(latest, liquidity(latest), None).liquid_months is None


def test_allocation_itemises_pension_accounts_with_units() -> None:
    types = {"p2": (A, "retirement"), "3a": (A, "retirement"), "pot": (A, "investment")}
    balances = {"p2": 80_000_00, "3a": 10_000_00, "pot": 1_000_00}
    positions = {
        "3a": [("Global stocks", 7_000_00), ("Swiss stocks", 2_500_00), ("Cash", 500_00)],
        "pot": [("Global stocks", 1_000_00)],
    }
    lines = {
        line.label: line
        for line in allocation(types, balances, positions, {"p2": "Pillar 2", "3a": "3a"})
    }
    assert lines["Pillar 2"].amount_minor == 80_000_00
    assert lines["Pillar 2"].family == "Pension, mix not known"
    assert "3a" not in lines  # itemised from its units
    assert lines["Global stocks"].amount_minor == 8_000_00
    assert lines["Global stocks"].pension_minor == 7_000_00
    assert lines["Cash in funds"].family == "Cash and savings"
    assert lines["Cash in funds"].pension_minor == 500_00
    assert sum(line.amount_minor for line in lines.values()) == 91_000_00


def test_private_equity_is_illiquid_flat_and_a_line_of_its_own() -> None:
    from money_man.engine.forecast import default_method

    day = date(2026, 12, 23)
    rows = [row(day, "bank", A, "cash", 1_000), row(day, "pe", A, "private_equity", 3_000)]
    latest = composition_history(rows)[-1]
    assert latest.assets == {"cash": 1_000_00, "private_equity": 3_000_00}
    found = {b.key: b for b in liquidity(latest, [])}
    assert found["illiquid"].amount_minor == 3_000_00 and found["days"].amount_minor == 0
    assert "private equity" in found["illiquid"].detail
    types = {"bank": (A, "cash"), "pe": (A, "private_equity")}
    lines = allocation(types, {"bank": 1_000_00, "pe": 3_000_00}, {})
    assert [(x.label, x.family) for x in lines][0] == ("Private equity", "Private equity")
    assert default_method("private_equity", "Shares") == "flat"
