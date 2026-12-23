"""Flows estimated from consecutive balance snapshots, net of transfers (ROADMAP.md section 4).

Everything is in **net-worth terms**: an asset counts positively and a liability negatively, so
paying 500 off a mortgage from cash is -500 on the cash account and +500 on the mortgage.
For each account and each pair of consecutive snapshots:

    balance change  = signed closing value - signed opening value
    transfer net    = transfers in - transfers out (dated after the opening snapshot, up to and
                      including the closing one)
    external flow   = balance change - transfer net - valuation change

The external flow is what entered or left the user's own perimeter. Summed over all accounts it
is the estimated saving of the period, and transfers cancel out exactly.

Valuation change: for an account whose money in and out is recorded in the app (an account
with positions, for periods starting on or after ``investments.trades_tracked_from``), every
buy or sale is a transfer or a trade paid from outside, so

    valuation change = balance change - transfer net - trades paid from outside
    external flow    = trades paid from outside

and the flow has medium confidence. Otherwise the valuation change is 0, so for
market-dependent accounts the external flow still contains market moves (low confidence).

An account missing from one of the two snapshots counts as 0 there (opened or closed).

When imported statements cover an account for a whole period, its transactions (other than
transfer legs) give the exact part of the external flow; the estimate is unchanged and the rest
is shown as unexplained (fees, missing rows, interest). Saving totals still come from balances
only, so nothing is counted twice.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from itertools import pairwise

from ..data.repository import AccountRecord, EntryRow, TransferRow
from ..models.account import AccountSide

# Balance changes of these accounts include market or appraisal moves.
LOW_CONFIDENCE_TYPES = frozenset(
    {
        "investment",
        "brokerage",
        "retirement",
        "real_estate",
        "private_equity",
        "employee_equity",
        "other",
    }
)


def confidence_for(account_type: str) -> str:
    return "low" if account_type in LOW_CONFIDENCE_TYPES else "medium"


@dataclass(frozen=True)
class FlowEstimate:
    account_id: str
    account_name: str
    account_type: str
    from_date: date
    to_date: date
    balance_change_minor: int
    transfer_net_minor: int
    valuation_change_minor: int
    external_flow_minor: int
    confidence: str
    exact_flow_minor: int | None = None  # from transactions, when statements cover the period

    @property
    def flow_type(self) -> str:
        return "estimated" if self.exact_flow_minor is None else "reconciled"

    @property
    def unexplained_minor(self) -> int | None:
        if self.exact_flow_minor is None:
            return None
        return self.external_flow_minor - self.exact_flow_minor


@dataclass(frozen=True)
class PeriodSummary:
    from_date: date
    to_date: date
    net_worth_change_minor: int
    external_flow_minor: int  # estimated saving of the period
    low_confidence_minor: int  # part of it coming from market-dependent accounts
    transfer_total_minor: int  # always 0: transfers cancel out

    @property
    def medium_confidence_minor(self) -> int:
        return self.external_flow_minor - self.low_confidence_minor


def _signed(side: AccountSide, amount_minor: int) -> int:
    return amount_minor if side == AccountSide.ASSET else -amount_minor


def estimate_flows(
    rows: Iterable[EntryRow],
    transfers: Sequence[TransferRow],
    accounts: Sequence[AccountRecord],
    tracked: Mapping[str, date] | None = None,
    outside_trades: Sequence[tuple[str, date, int]] = (),
) -> list[FlowEstimate]:
    """``tracked``: account id -> the date from which its money in and out is recorded.
    ``outside_trades``: (account id, date, cash) of trades not paid from own accounts."""
    tracked = tracked or {}
    by_id = {account.id: account for account in accounts}
    balances: dict[date, dict[str, int]] = {}
    for row in rows:
        balances.setdefault(row.snapshot_date, {})[row.account_id] = _signed(
            row.side, row.amount_minor
        )
    dates = sorted(balances)

    flows: list[FlowEstimate] = []
    for start, end in pairwise(dates):
        opening, closing = balances[start], balances[end]
        transfer_net: dict[str, int] = {}
        for transfer in transfers:
            if start < transfer.transfer_date <= end:
                transfer_net[transfer.to_account_id] = (
                    transfer_net.get(transfer.to_account_id, 0) + transfer.amount_minor
                )
                transfer_net[transfer.from_account_id] = (
                    transfer_net.get(transfer.from_account_id, 0) - transfer.amount_minor
                )
        for account_id in sorted(opening.keys() | closing.keys() | transfer_net.keys()):
            change = closing.get(account_id, 0) - opening.get(account_id, 0)
            net = transfer_net.get(account_id, 0)
            if change == 0 and net == 0:
                continue
            account = by_id[account_id]
            since = tracked.get(account_id)
            if since is not None and start >= since:
                outside = sum(
                    cash
                    for a, day, cash in outside_trades
                    if a == account_id and start < day <= end
                )
                valuation, external, confidence = change - net - outside, outside, "medium"
            else:
                valuation, external = 0, change - net
                confidence = confidence_for(account.account_type)
            flows.append(
                FlowEstimate(
                    account_id=account_id,
                    account_name=account.name,
                    account_type=account.account_type,
                    from_date=start,
                    to_date=end,
                    balance_change_minor=change,
                    transfer_net_minor=net,
                    valuation_change_minor=valuation,
                    external_flow_minor=external,
                    confidence=confidence,
                )
            )
    return flows


def summarize_periods(flows: Iterable[FlowEstimate]) -> list[PeriodSummary]:
    totals: dict[tuple[date, date], list[int]] = {}
    for flow in flows:
        total = totals.setdefault((flow.from_date, flow.to_date), [0, 0, 0, 0])
        total[0] += flow.balance_change_minor
        total[1] += flow.external_flow_minor
        if flow.confidence == "low":
            total[2] += flow.external_flow_minor
        total[3] += flow.transfer_net_minor
    return [
        PeriodSummary(start, end, values[0], values[1], values[2], values[3])
        for (start, end), values in sorted(totals.items())
    ]


def covers(ranges: Iterable[tuple[date, date]], start: date, end: date) -> bool:
    """Whether the union of the date ranges contains every day from start to end."""
    day = start
    for low, high in sorted(ranges):
        if low > day:
            break
        if high >= day:
            day = high + timedelta(days=1)
        if day > end:
            return True
    return day > end


def attach_exact_flows(
    flows: Iterable[FlowEstimate],
    transactions: Iterable[tuple[str, date, int, bool]],
    coverage: Mapping[str, Sequence[tuple[date, date]]],
) -> list[FlowEstimate]:
    """Add the exact part to flows whose account has statements for the whole period.

    ``transactions``: (account_id, date, signed amount, is a transfer leg).
    """
    by_account: dict[str, list[tuple[date, int]]] = {}
    for account_id, day, signed, is_transfer in transactions:
        if not is_transfer:
            by_account.setdefault(account_id, []).append((day, signed))
    result = []
    for flow in flows:
        ranges = coverage.get(flow.account_id)
        if ranges and covers(ranges, flow.from_date + timedelta(days=1), flow.to_date):
            exact = sum(
                signed
                for day, signed in by_account.get(flow.account_id, [])
                if flow.from_date < day <= flow.to_date
            )
            flow = replace(flow, exact_flow_minor=exact)
        result.append(flow)
    return result
