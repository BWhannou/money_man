"""Estimated flows between snapshots, and the month summary of transactions."""

from ..data.repository import Repository, StoredFlow
from ..engine.budget import MonthSummary, TransferMove, monthly_summary
from ..engine.cash_flow import FlowEstimate, attach_exact_flows, estimate_flows


def compute_flows(repository: Repository) -> list[FlowEstimate]:
    since = repository.trades_tracked_from()
    tracked = (
        {p.account_id: since for p in repository.list_positions()} if since is not None else {}
    )
    flows = estimate_flows(
        repository.entry_rows(),
        repository.list_transfers(),
        repository.list_accounts(),
        tracked,
        repository.outside_trades(),
    )
    coverage = repository.statement_coverage()
    if not coverage:
        return flows
    transactions = (
        (t.account_id, t.transaction_date, t.signed_minor, t.transfer_id is not None)
        for t in repository.list_transactions()
    )
    return attach_exact_flows(flows, transactions, coverage)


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
            exact_flow_minor=f.exact_flow_minor,
        )
        for f in flows
    )
    return flows


def month_summary(repository: Repository, month: str) -> MonthSummary:
    """Income, expenses, budget versus actual, saving and investment rate for one month."""
    categories = {c.id: (c.name, c.kind) for c in repository.list_categories()}
    budgets = [(b.category_id, b.month, b.amount_minor) for b in repository.list_budgets()]
    types = {a.id: a.account_type for a in repository.list_accounts()}
    moves = [
        TransferMove(
            t.transfer_date, types[t.from_account_id], types[t.to_account_id], t.amount_minor
        )
        for t in repository.list_transfers()
    ]
    return monthly_summary(
        month, repository.list_transactions(month=month), categories, budgets, moves
    )
