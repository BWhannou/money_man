"""The balance sheet's structure for the Overview: composition, liquidity, ratios."""

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal

from ..data.portfolio_store import CASH_ID, InstrumentMix
from ..data.repository import Repository
from ..engine.portfolio import PositionRow
from ..engine.structure import (
    AllocationLine,
    Bucket,
    Composition,
    GroupAmount,
    Ratios,
    YearChange,
    account_groups,
    allocation,
    composition_history,
    liquidity,
    ratios,
    yearly_changes,
)
from ..models.money import round_to_minor
from .cash_projection import monthly_outflows
from .investments import equity_summary


@dataclass(frozen=True)
class AccountCost:
    name: str
    value_minor: int  # what its positions are worth
    yearly_minor: int  # their ongoing costs over a year, at today's value

    @property
    def ratio(self) -> Decimal | None:
        return Decimal(self.yearly_minor) / self.value_minor if self.value_minor else None


@dataclass(frozen=True)
class FundCosts:
    """What the funds held cost a year (factsheet ongoing costs x today's value)."""

    accounts: list[AccountCost]  # largest cost first
    unknown: list[str] = field(default_factory=list)  # funds held without a cost

    @property
    def value_minor(self) -> int:
        return sum(a.value_minor for a in self.accounts)

    @property
    def yearly_minor(self) -> int:
        return sum(a.yearly_minor for a in self.accounts)

    @property
    def ratio(self) -> Decimal | None:
        return Decimal(self.yearly_minor) / self.value_minor if self.value_minor else None


def fund_costs(positions: list[PositionRow], names: dict[str, str]) -> FundCosts:
    values: dict[str, int] = {}
    costs: dict[str, Decimal] = {}
    unknown: set[str] = set()
    for p in positions:
        if p.price is None or not p.quantity or p.value_minor <= 0:
            continue
        values[p.account_id] = values.get(p.account_id, 0) + p.value_minor
        if p.expense_ratio is not None:
            costs[p.account_id] = costs.get(p.account_id, Decimal(0)) + (
                p.expense_ratio * p.value_minor
            )
        elif p.instrument_id != CASH_ID:  # cash in the account costs nothing
            unknown.add(p.name)
    accounts = [
        AccountCost(
            names.get(a, a),
            value,
            int(costs.get(a, Decimal(0)).quantize(Decimal(1), ROUND_HALF_EVEN)),
        )
        for a, value in values.items()
    ]
    return FundCosts(sorted(accounts, key=lambda a: (-a.yearly_minor, a.name)), sorted(unknown))


def look_through(
    positions: list[PositionRow], mixes: dict[str, InstrumentMix]
) -> dict[str, list[tuple[str, int]]]:
    """Per account, (asset class, CHF value) of its positions, a mixed fund split by its
    factsheet (the rounding rest goes to its largest part)."""
    held: dict[str, list[tuple[str, int]]] = {}
    for p in positions:
        if p.price is None:
            continue
        mix = mixes.get(p.instrument_id)
        if mix is None or not mix.parts:
            held.setdefault(p.account_id, []).append((p.asset_class, p.value_minor))
            continue
        parts = [(c, int(w * p.value_minor)) for c, w in mix.parts]
        parts[0] = (parts[0][0], parts[0][1] + p.value_minor - sum(v for _, v in parts))
        held.setdefault(p.account_id, []).extend(parts)
    return held


@dataclass(frozen=True)
class StructureSummary:
    history: list[Composition]
    years: list[YearChange]
    buckets: list[Bucket]
    allocation: list[AllocationLine]
    ratios: Ratios
    costs: FundCosts = field(default_factory=lambda: FundCosts([]))
    mixes_as_of: list[date] = field(default_factory=list)  # factsheet dates of mixes in use
    groups: list[GroupAmount] = field(default_factory=list)  # the latest, by account group

    @property
    def latest(self) -> Composition:
        return self.history[-1]


def structure_summary(repository: Repository) -> StructureSummary | None:
    rows = repository.entry_rows()
    history = composition_history(rows)
    if not history:
        return None
    latest = history[-1]
    all_accounts = repository.list_accounts()
    accounts = {a.id: (a.side, a.account_type) for a in all_accounts}
    names = {a.id: a.name for a in all_accounts}
    balances = {
        r.account_id: r.amount_minor for r in rows if r.snapshot_date == latest.snapshot_date
    }
    held = [p for p in repository.list_positions() if p.quantity]
    mixes = repository.instrument_mixes()
    positions = look_through(held, mixes)
    used = sorted({mixes[p.instrument_id].as_of for p in held if p.instrument_id in mixes})
    restricted: list[tuple[date, int]] = []
    equity = equity_summary(repository, latest.snapshot_date)
    if equity.price is not None:
        for event in equity.calendar:
            if event.restricted_shares:
                restricted.append(
                    (event.vest_date, round_to_minor(equity.price * event.restricted_shares)[0])
                )
    buckets = liquidity(latest, restricted)
    return StructureSummary(
        history=history,
        years=yearly_changes(history),
        buckets=buckets,
        allocation=allocation(accounts, balances, positions, names),
        ratios=ratios(latest, buckets, monthly_outflows(repository)),
        costs=fund_costs(held, names),
        mixes_as_of=used,
        groups=account_groups(rows, latest.snapshot_date),
    )
