"""Equity plan analysis per plan year ("cycle"), ROADMAP.md section 5.

For one cycle, valued at the current share price ``P``:

    cost              = sum of purchase quantity x purchase price
    notional          = matching + dividend-equivalent shares
    withholding       = 1 - delivered / notional          (vested cycles: measured)
                      = the assumption                     (unvested cycles)
    plan value (net)  = (bought + notional x (1 - withholding)) x P
                        (vested cycles: bought + delivered shares)
    plan value gross  = (bought + notional) x P
    baseline          = bought x P   (the same money, no plan: no match)
    plan extra        = plan value (net) - baseline
    return            = plan value (net) / cost - 1
    per year          = (1 + return) ^ (1 / years) - 1, years from the cost-weighted mean
                        purchase date to the valuation date

Sold shares (confirmations of sale) count at their net proceeds instead of ``P``: the sale
price, less the sale's fees split by quantity. In the baseline, sold purchased shares count at
the same net proceeds, so selling neither adds to nor takes from what the plan adds. The
valuation date is then the value-weighted mean of the sale dates and today. Shares never
recorded as sold are valued as if still held. The withholding assumption is unconfirmed (see
ROADMAP.md).
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Decimal

from ..models.equity_plan import (
    AwardKind,
    AwardStatus,
    EquityPlanAward,
    EquityPlanPurchase,
    EquityPlanSaleLot,
    LotSource,
)
from ..models.money import round_to_minor

DEFAULT_WITHHOLDING = Decimal("0.37")
_RATE = Decimal("0.0001")


def _chf_minor(amount: Decimal) -> int:
    return round_to_minor(amount)[0]


@dataclass(frozen=True)
class CycleResult:
    plan_year: int
    vest_date: date
    vested: bool
    purchases: int
    bought: int
    outstanding_bought: int
    cost_minor: int
    matched: Decimal
    dividend_equivalents: Decimal
    delivered: Decimal
    withholding: Decimal  # measured when vested, assumed otherwise
    withholding_measured: bool
    unvested_notional: Decimal
    value_minor: int  # net of withholding
    gross_value_minor: int
    baseline_minor: int
    years: Decimal
    sold: int = 0  # shares sold (purchased + delivered)
    realized_minor: int = 0  # their net proceeds, included in value_minor

    @property
    def held_value_minor(self) -> int:
        return self.value_minor - self.realized_minor

    @property
    def notional(self) -> Decimal:
        return self.matched + self.dividend_equivalents

    @property
    def plan_extra_minor(self) -> int:
        return self.value_minor - self.baseline_minor

    @property
    def total_return(self) -> Decimal | None:
        return _ratio(self.value_minor, self.cost_minor)

    @property
    def baseline_return(self) -> Decimal | None:
        return _ratio(self.baseline_minor, self.cost_minor)

    @property
    def annual_return(self) -> Decimal | None:
        return annualize(self.total_return, self.years)


def _ratio(value_minor: int, cost_minor: int) -> Decimal | None:
    if cost_minor <= 0:
        return None
    return (Decimal(value_minor) / Decimal(cost_minor) - 1).quantize(_RATE, ROUND_HALF_EVEN)


def annualize(total: Decimal | None, years: Decimal) -> Decimal | None:
    if total is None or years <= 0 or total <= -1:
        return None
    yearly = (1 + float(total)) ** (1 / float(years)) - 1
    return Decimal(str(yearly)).quantize(_RATE, ROUND_HALF_EVEN)


def measured_withholding(cycles_awards: Iterable[EquityPlanAward]) -> Decimal | None:
    """1 - delivered / vested notional over every vested cycle (weighted by notional)."""
    notional = delivered = Decimal(0)
    for award in cycles_awards:
        if award.status != AwardStatus.VESTED:
            continue
        if award.kind == AwardKind.DELIVERY:
            delivered += award.quantity
        else:
            notional += award.quantity
    if notional <= 0 or delivered <= 0:
        return None
    return (1 - delivered / notional).quantize(_RATE, ROUND_HALF_EVEN)


def _mean_date(weighted: Sequence[tuple[date, Decimal]]) -> date:
    total = sum((w for _, w in weighted), Decimal(0))
    first = min(d for d, _ in weighted)
    if total <= 0:
        return first
    offset = sum(((d - first).days * w for d, w in weighted), Decimal(0)) / total
    return first + timedelta(days=round(offset))


def _value_date(weighted: Sequence[tuple[date, Decimal]]) -> date:
    """Value-weighted mean date; ``weighted`` always ends with (as_of, held value)."""
    positive = [(d, w) for d, w in weighted if w > 0]
    return _mean_date(positive) if positive else weighted[-1][0]


def analyse_cycles(
    purchases: Sequence[EquityPlanPurchase],
    awards: Sequence[EquityPlanAward],
    price: Decimal,
    as_of: date,
    assumed_withholding: Decimal = DEFAULT_WITHHOLDING,
    sold: Sequence[EquityPlanSaleLot] = (),
) -> list[CycleResult]:
    results = []
    for year in sorted({p.plan_year for p in purchases} | {a.plan_year for a in awards}):
        bought_rows = [p for p in purchases if p.plan_year == year]
        year_awards = [a for a in awards if a.plan_year == year]
        matched = sum((a.quantity for a in year_awards if a.kind == AwardKind.MATCH), Decimal(0))
        dividends = sum(
            (a.quantity for a in year_awards if a.kind == AwardKind.DIVIDEND_EQUIVALENT),
            Decimal(0),
        )
        delivered = sum(
            (a.quantity for a in year_awards if a.kind == AwardKind.DELIVERY), Decimal(0)
        )
        unvested = sum(
            (
                a.outstanding_quantity
                for a in year_awards
                if a.kind != AwardKind.DELIVERY and a.status == AwardStatus.UNVESTED
            ),
            Decimal(0),
        )
        vest_dates = [a.vest_date for a in year_awards] + [p.restriction_date for p in bought_rows]
        vest = max(vest_dates) if vest_dates else as_of
        vested = vest <= as_of and unvested == 0
        notional = matched + dividends
        if vested and notional > 0:
            withholding = (1 - delivered / notional).quantize(_RATE, ROUND_HALF_EVEN)
            net_notional = delivered
        else:
            withholding = assumed_withholding
            net_notional = notional * (1 - assumed_withholding)
        bought = sum(p.quantity for p in bought_rows)
        cost = sum((p.price * p.quantity for p in bought_rows), Decimal(0))
        mean = (
            _mean_date([(p.purchase_date, p.price * p.quantity) for p in bought_rows])
            if bought_rows
            else as_of
        )
        year_lots = [lot for lot in sold if lot.plan_year == year]
        sold_bought = sum(lot.quantity for lot in year_lots if lot.source == LotSource.PURCHASE)
        sold_delivered = sum(lot.quantity for lot in year_lots if lot.source == LotSource.DELIVERY)
        realized = sum(lot.net_minor for lot in year_lots)
        realized_bought = sum(
            lot.net_minor for lot in year_lots if lot.source == LotSource.PURCHASE
        )
        held_bought = max(bought - sold_bought, 0)
        held_notional = max(net_notional - sold_delivered, Decimal(0))
        held_minor = _chf_minor((held_bought + held_notional) * price)
        value = realized + held_minor
        gross = realized + _chf_minor(
            (held_bought + held_notional + notional - net_notional) * price
        )
        end = _value_date(
            [(lot.sale_date, Decimal(lot.net_minor)) for lot in year_lots]
            + [(as_of, Decimal(held_minor))]
        )
        results.append(
            CycleResult(
                plan_year=year,
                vest_date=vest,
                vested=vested,
                purchases=len(bought_rows),
                bought=bought,
                outstanding_bought=sum(p.outstanding_quantity for p in bought_rows),
                cost_minor=_chf_minor(cost),
                matched=matched,
                dividend_equivalents=dividends,
                delivered=delivered,
                withholding=withholding,
                withholding_measured=vested and notional > 0,
                unvested_notional=unvested,
                value_minor=value,
                gross_value_minor=gross,
                baseline_minor=realized_bought + _chf_minor(held_bought * price),
                years=(Decimal((end - mean).days) / Decimal("365.25")).quantize(
                    Decimal("0.01"), ROUND_HALF_EVEN
                ),
                sold=sold_bought + sold_delivered,
                realized_minor=realized,
            )
        )
    return results


@dataclass(frozen=True)
class VestingEvent:
    vest_date: date
    plan_years: tuple[int, ...]
    notional: Decimal  # unvested awards vesting that day
    gross_minor: int
    net_minor: int  # after the assumed withholding
    restricted_shares: int  # purchased shares released that day


def vesting_calendar(
    purchases: Sequence[EquityPlanPurchase],
    awards: Sequence[EquityPlanAward],
    price: Decimal,
    as_of: date,
    assumed_withholding: Decimal = DEFAULT_WITHHOLDING,
) -> list[VestingEvent]:
    days: dict[date, list] = {}
    for award in awards:
        if award.status == AwardStatus.UNVESTED and award.kind != AwardKind.DELIVERY:
            entry = days.setdefault(award.vest_date, [set(), Decimal(0), 0])
            entry[0].add(award.plan_year)
            entry[1] += award.outstanding_quantity
    for purchase in purchases:
        if purchase.outstanding_quantity and purchase.restriction_date > as_of:
            entry = days.setdefault(purchase.restriction_date, [set(), Decimal(0), 0])
            entry[0].add(purchase.plan_year)
            entry[2] += purchase.outstanding_quantity
    return [
        VestingEvent(
            vest_date=day,
            plan_years=tuple(sorted(years)),
            notional=notional,
            gross_minor=_chf_minor(notional * price),
            net_minor=_chf_minor(notional * (1 - assumed_withholding) * price),
            restricted_shares=shares,
        )
        for day, (years, notional, shares) in sorted(days.items())
    ]


@dataclass(frozen=True)
class Exposure:
    owned_minor: int  # employer shares on the balance sheet
    unvested_gross_minor: int  # not in net worth; lost if employment ends today
    unvested_net_minor: int
    net_worth_minor: int
    liquid_minor: int

    @property
    def share_of_net_worth(self) -> Decimal | None:
        return _share(self.owned_minor, self.net_worth_minor)

    @property
    def share_of_liquid(self) -> Decimal | None:
        return _share(self.owned_minor, self.liquid_minor)


def _share(part: int, whole: int) -> Decimal | None:
    if whole <= 0:
        return None
    return (Decimal(part) / Decimal(whole)).quantize(_RATE, ROUND_HALF_EVEN)


def exposure(
    awards: Sequence[EquityPlanAward],
    price: Decimal,
    owned_minor: int,
    net_worth_minor: int,
    liquid_minor: int,
    assumed_withholding: Decimal = DEFAULT_WITHHOLDING,
) -> Exposure:
    unvested = sum(
        (
            a.outstanding_quantity
            for a in awards
            if a.status == AwardStatus.UNVESTED and a.kind != AwardKind.DELIVERY
        ),
        Decimal(0),
    )
    return Exposure(
        owned_minor=owned_minor,
        unvested_gross_minor=_chf_minor(unvested * price),
        unvested_net_minor=_chf_minor(unvested * (1 - assumed_withholding) * price),
        net_worth_minor=net_worth_minor,
        liquid_minor=liquid_minor,
    )
