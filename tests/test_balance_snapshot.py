from datetime import date
from decimal import Decimal

from money_man.models.account import AccountSide
from money_man.models.balance import BalanceEntry, BalanceSnapshot


def test_net_worth_uses_assets_minus_liabilities() -> None:
    snapshot = BalanceSnapshot.create(
        "fixture",
        date(2026, 12, 14),
        [
            BalanceEntry("cash", Decimal("10.00"), AccountSide.ASSET),
            BalanceEntry("brokerage", Decimal("40.00"), AccountSide.ASSET),
            BalanceEntry("mortgage", Decimal("30.00"), AccountSide.LIABILITY),
        ],
    )

    assert snapshot.net_worth() == Decimal("20.00")


def test_inferred_flow_is_difference_between_snapshots() -> None:
    previous = BalanceSnapshot.create(
        "previous",
        date(2026, 11, 14),
        [BalanceEntry("cash", Decimal("8000.00"), AccountSide.ASSET)],
    )
    current = BalanceSnapshot.create(
        "current",
        date(2026, 12, 14),
        [BalanceEntry("cash", Decimal("10500.00"), AccountSide.ASSET)],
    )

    assert current.inferred_net_flow(previous)["cash"] == Decimal("2500.00")
