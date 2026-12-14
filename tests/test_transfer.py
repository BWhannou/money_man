from datetime import date
from decimal import Decimal

import pytest

from money_man.models.account import Account, AccountSide
from money_man.models.transfer import Transfer, transfer_net


def fixture_transfers(data) -> list[Transfer]:
    return [
        Transfer(
            t["id"],
            date.fromisoformat(t["transfer_date"]),
            t["from_account_id"],
            t["to_account_id"],
            Decimal(t["amount"]),
        )
        for t in data["transfers"]
    ]


def test_transfer_net_matches_fixture(fixture_data) -> None:
    transfers = fixture_transfers(fixture_data)
    expected = fixture_data["expected"]["transfer_net_2026-11-14_to_2026-12-14"]

    for account_id, amount in expected.items():
        net = transfer_net(transfers, account_id, date(2026, 11, 14), date(2026, 12, 14))
        assert net == Decimal(amount)


def test_transfers_net_to_zero_across_accounts(fixture_data) -> None:
    transfers = fixture_transfers(fixture_data)
    accounts = [a["id"] for a in fixture_data["accounts"]]

    total = sum(
        (transfer_net(transfers, a, date(2026, 11, 14), date(2026, 12, 14)) for a in accounts),
        start=Decimal("0"),
    )

    assert total == Decimal("0")


def test_transfer_on_opening_date_is_excluded() -> None:
    transfer = Transfer("t", date(2026, 11, 14), "a", "b", Decimal("10"))

    assert transfer_net([transfer], "b", date(2026, 11, 14), date(2026, 12, 14)) == 0


@pytest.mark.parametrize(
    ("source", "destination", "amount"),
    [("a", "a", Decimal("10")), ("a", "b", Decimal("0")), ("a", "b", Decimal("-5"))],
)
def test_invalid_transfers_are_rejected(source: str, destination: str, amount: Decimal) -> None:
    with pytest.raises(ValueError):
        Transfer("t", date(2026, 12, 1), source, destination, amount)


def test_non_chf_account_is_rejected() -> None:
    with pytest.raises(ValueError):
        Account("usd", "USD account", AccountSide.ASSET, "cash", currency="USD")


def test_money_conversion_is_exact() -> None:
    from money_man.models.money import from_minor, to_minor

    assert to_minor("249500.10") == 24950010
    assert from_minor(24950010) == Decimal("249500.10")
    with pytest.raises(ValueError):
        to_minor("0.005")


def test_round_to_minor_separates_noise_from_rounding() -> None:
    from money_man.models.money import round_to_minor

    assert round_to_minor(13.860000000000001) == (1386, False)
    assert round_to_minor(4000.333) == (400033, True)
    assert round_to_minor(3000.125) == (300012, True)  # half to even
    assert round_to_minor(-50) == (-5000, False)
