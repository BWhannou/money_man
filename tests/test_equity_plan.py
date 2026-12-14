from datetime import date
from decimal import Decimal

import pytest

from money_man.models.equity_plan import (
    AwardKind,
    AwardStatus,
    EquityPlanAward,
    EquityPlanPurchase,
    matching_quantity,
    vest_date_for,
    withholding_rate,
)


def purchases(data) -> dict[str, EquityPlanPurchase]:
    return {
        p["id"]: EquityPlanPurchase(
            p["id"],
            "employer-shares",
            "EMPLOYER",
            p["plan_year"],
            date.fromisoformat(p["purchase_date"]),
            p["quantity"],
            Decimal(p["price"]),
            date.fromisoformat(p["restriction_date"]),
            p["outstanding_quantity"],
        )
        for p in data["equity_plan"]["purchases"]
    }


def awards(data) -> list[EquityPlanAward]:
    return [
        EquityPlanAward(
            a["id"],
            "employer-shares",
            "EMPLOYER",
            a["plan_year"],
            AwardKind(a["kind"]),
            Decimal(a["quantity"]),
            Decimal(a["outstanding_quantity"]),
            date.fromisoformat(a["grant_date"]),
            date.fromisoformat(a["vest_date"]),
            AwardStatus(a["status"]),
            a["purchase_id"],
        )
        for a in data["equity_plan"]["awards"]
    ]


def test_fixture_follows_plan_rules(fixture_data) -> None:
    plan = fixture_data["equity_plan"]
    bought = purchases(fixture_data)

    for purchase in bought.values():
        assert purchase.restriction_date == vest_date_for(purchase.plan_year)
    for award in awards(fixture_data):
        assert award.vest_date == vest_date_for(award.plan_year, plan["vesting_years"])
        if award.kind == AwardKind.MATCH:
            assert award.purchase_id is not None
            purchase = bought[award.purchase_id]
            assert award.grant_date == purchase.purchase_date
            assert award.quantity == matching_quantity(purchase.quantity, plan["match_ratio"])


def test_fixture_share_counts(fixture_data) -> None:
    bought = purchases(fixture_data).values()
    all_awards = awards(fixture_data)
    delivered = sum(a.quantity for a in all_awards if a.kind == AwardKind.DELIVERY)
    unvested = sum(a.outstanding_quantity for a in all_awards if a.status == AwardStatus.UNVESTED)

    assert (
        sum(p.quantity for p in bought) + delivered
        == fixture_data["expected"]["owned_employer_shares"]
    )
    assert unvested == Decimal(fixture_data["expected"]["unvested_notional_shares"])


def test_withholding_rate_from_delivery(fixture_data) -> None:
    plan_2023 = [a for a in awards(fixture_data) if a.plan_year == 2023]
    vested = sum(a.quantity for a in plan_2023 if a.kind != AwardKind.DELIVERY)
    delivered = sum(a.quantity for a in plan_2023 if a.kind == AwardKind.DELIVERY)

    rate = withholding_rate(vested, delivered).quantize(Decimal("0.0001"))

    assert rate == Decimal(fixture_data["expected"]["withholding_rate_2023"])


@pytest.mark.parametrize(
    ("purchased", "matched"),
    [(0, "0.000"), (3, "1.000"), (16, "5.333"), (17, "5.667"), (26, "8.667"), (30, "10.000")],
)
def test_matching_quantity_is_fractional(purchased: int, matched: str) -> None:
    assert matching_quantity(purchased) == Decimal(matched)


def test_all_purchases_of_a_plan_year_vest_on_1_march_three_years_later() -> None:
    assert vest_date_for(2024) == date(2027, 3, 1)
    assert vest_date_for(2026) == date(2029, 3, 1)


def test_purchase_is_restricted_until_vesting() -> None:
    purchase = EquityPlanPurchase(
        "p", "acc", "X", 2026, date(2026, 7, 10), 17, Decimal("41.975"), date(2029, 3, 1), 17
    )

    assert purchase.cost == Decimal("713.575")
    assert purchase.is_restricted(date(2029, 2, 28))
    assert not purchase.is_restricted(date(2029, 3, 1))


def test_match_requires_its_purchase() -> None:
    with pytest.raises(ValueError):
        EquityPlanAward(
            "a",
            "acc",
            "X",
            2026,
            AwardKind.MATCH,
            Decimal("1"),
            Decimal("1"),
            date(2026, 7, 10),
            date(2029, 3, 1),
        )


def test_dividend_equivalent_needs_no_purchase() -> None:
    award = EquityPlanAward(
        "d",
        "acc",
        "X",
        2025,
        AwardKind.DIVIDEND_EQUIVALENT,
        Decimal("0.155"),
        Decimal("0.155"),
        date(2026, 4, 23),
        date(2028, 3, 1),
    )

    assert award.status == AwardStatus.UNVESTED


def test_award_cannot_vest_before_grant() -> None:
    with pytest.raises(ValueError):
        EquityPlanAward(
            "a",
            "acc",
            "X",
            2026,
            AwardKind.DELIVERY,
            Decimal("1"),
            Decimal("0"),
            date(2026, 3, 15),
            date(2026, 3, 14),
        )
