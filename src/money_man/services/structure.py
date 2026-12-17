"""The balance sheet's structure for the Overview: composition, liquidity, ratios."""

from dataclasses import dataclass
from datetime import date

from ..data.repository import Repository
from ..engine.structure import (
    AllocationLine,
    Bucket,
    Composition,
    Ratios,
    YearChange,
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
class StructureSummary:
    history: list[Composition]
    years: list[YearChange]
    buckets: list[Bucket]
    allocation: list[AllocationLine]
    ratios: Ratios

    @property
    def latest(self) -> Composition:
        return self.history[-1]


def structure_summary(repository: Repository) -> StructureSummary | None:
    rows = repository.entry_rows()
    history = composition_history(rows)
    if not history:
        return None
    latest = history[-1]
    accounts = {a.id: (a.side, a.account_type) for a in repository.list_accounts()}
    balances = {
        r.account_id: r.amount_minor for r in rows if r.snapshot_date == latest.snapshot_date
    }
    positions: dict[str, list[tuple[str, int]]] = {}
    for p in repository.list_positions():
        if p.price is not None:
            positions.setdefault(p.account_id, []).append((p.asset_class, p.value_minor))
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
        allocation=allocation(accounts, balances, positions),
        ratios=ratios(latest, buckets, monthly_outflows(repository)),
    )
