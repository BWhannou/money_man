"""Operations that combine storage and calculations, shared by the app and the CLI."""

from .data.repository import Repository, StoredFlow
from .engine.cash_flow import FlowEstimate, estimate_flows


def compute_flows(repository: Repository) -> list[FlowEstimate]:
    return estimate_flows(
        repository.entry_rows(), repository.list_transfers(), repository.list_accounts()
    )


def refresh_estimated_flows(repository: Repository) -> list[FlowEstimate]:
    """Recompute every estimated flow and store it for review. Call after any change."""
    flows = compute_flows(repository)
    snapshot_ids = {s.snapshot_date: s.id for s in repository.list_snapshots()}
    repository.replace_estimated_flows(
        StoredFlow(
            account_id=f.account_id,
            from_snapshot_id=snapshot_ids[f.from_date],
            to_snapshot_id=snapshot_ids[f.to_date],
            balance_change_minor=f.balance_change_minor,
            transfer_net_minor=f.transfer_net_minor,
            valuation_change_minor=f.valuation_change_minor,
            external_flow_minor=f.external_flow_minor,
            confidence=f.confidence,
        )
        for f in flows
    )
    return flows
