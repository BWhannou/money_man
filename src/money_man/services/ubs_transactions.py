"""A UBS transaction list against what the app holds: the account's recorded trades
(engine/trade_check.py), before it is imported."""

from datetime import date

from ..data.repository import Repository
from ..data.ubs_transactions_import import MONEY_IN, MONEY_OUT, UbsTransactionList
from ..engine.trade_check import BankTrade, RecordedTrade, TradeCheck, check_trades
from ..models.money import amount_text


def bank_trades(repository: Repository, portfolio: UbsTransactionList) -> list[BankTrade]:
    """The list's purchases and sales, each with the app's instrument of its ISIN."""
    by_isin: dict[str, str] = {}
    for instrument_id, isin, _ in repository.instrument_keys():
        if isin:
            by_isin[isin] = instrument_id
        by_isin.setdefault(instrument_id, instrument_id)  # an instrument named by its ISIN
    trades = []
    for t in portfolio.transactions:
        if t.kind not in (MONEY_IN, MONEY_OUT) or t.units is None:
            continue
        sign = 1 if t.kind == MONEY_IN else -1
        label = (
            f"{t.trade_date:%d.%m.%Y} {t.name[:24]} "
            f"{'+' if sign > 0 else '-'}{amount_text(t.amount_minor, grouped=True)}"
        )
        trades.append(
            BankTrade(
                t.trade_date,
                by_isin.get(t.isin),
                t.flow_minor,
                sign * t.units,
                label,
                t.isin,
                t.name,
            )
        )
    return trades


def trade_check(
    repository: Repository,
    account_id: str,
    portfolio: UbsTransactionList,
    period: tuple[date, date],
) -> TradeCheck:
    start, end = period
    recorded = [
        RecordedTrade(t.id, t.trade_date, t.instrument_id, t.cash_minor, t.units)
        for t in repository.list_trades(account_id)
        if start <= t.trade_date <= end
    ]
    return check_trades(bank_trades(repository, portfolio), recorded, end)
