"""Matching a UBS positions export with what the app holds, before it is imported.

Each security of the export is matched with an instrument the app knows, in this order:
its ISIN; the Yahoo symbol Yahoo's search gives for the ISIN (an instrument with that
symbol or ticker); the same number of units in the account (one position only). Else it
becomes a new instrument named by its ISIN, priced on Yahoo by the symbol found.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal

from ..data.portfolio_store import CASH_ID
from ..data.repository import Repository
from ..data.ubs_positions_import import UbsHolding, UbsPortfolio
from ..engine.portfolio import PositionRow

Search = Callable[[str], str | None]  # ISIN -> Yahoo symbol


@dataclass(frozen=True)
class HoldingMatch:
    holding: UbsHolding
    instrument_id: str | None  # None: a new instrument, named by its ISIN
    how: str  # "ISIN", "Yahoo symbol", "same units" or "new"
    symbol: str | None  # found by ISIN on Yahoo
    before: PositionRow | None  # the account's position before the import
    asset_class: str

    @property
    def units_change(self) -> Decimal:
        return self.holding.units - (self.before.quantity if self.before else Decimal(0))


@dataclass
class PortfolioPreview:
    portfolio: UbsPortfolio
    account_id: str | None
    matches: list[HoldingMatch] = field(default_factory=list)
    dropped: list[PositionRow] = field(default_factory=list)  # held, not in the export
    cash_before: Decimal = Decimal(0)

    @property
    def instrument_map(self) -> dict[str, str]:
        return {m.holding.isin: m.instrument_id for m in self.matches if m.instrument_id}


def guess_asset_class(name: str) -> str:
    text = name.lower()
    if "real estate" in text:
        return "Real Estate"
    if "bond" in text:
        return "Bonds"
    if "switzerland" in text or "swiss" in text:
        return "Swiss stocks"
    return "Global stocks"


class SymbolCache:
    """Yahoo symbols by ISIN, each searched once."""

    def __init__(self, search: Search) -> None:
        self.search = search
        self.found: dict[str, str | None] = {}

    def __call__(self, isin: str) -> str | None:
        if isin not in self.found:
            self.found[isin] = self.search(isin)
        return self.found[isin]


def preview_portfolio(
    repository: Repository, portfolio: UbsPortfolio, account_id: str | None, symbols: SymbolCache
) -> PortfolioPreview:
    keys = repository.instrument_keys()
    by_isin = {isin: i for i, isin, _ in keys if isin}
    held = repository.list_positions(account_id) if account_id else []
    by_id = {p.instrument_id: p for p in held}
    preview = PortfolioPreview(portfolio, account_id)
    cash = by_id.get(CASH_ID)
    preview.cash_before = cash.quantity if cash else Decimal(0)
    taken: set[str] = set()
    for h in portfolio.holdings:
        symbol = symbols(h.isin)
        instrument_id, how = by_isin.get(h.isin), "ISIN"
        if instrument_id is None and symbol:
            base = symbol.split(".")[0]
            candidates = [
                i
                for i, isin, quote in keys
                if isin is None and (quote == symbol or i == symbol or (i == base and not quote))
            ]
            if candidates:
                instrument_id, how = candidates[0], "Yahoo symbol"
        if instrument_id is None:
            same = [
                p
                for p in held
                if p.quantity == h.units
                and p.instrument_id not in taken
                and p.instrument_id != CASH_ID
                and p.instrument_id not in by_isin.values()
            ]
            if len(same) == 1:
                instrument_id, how = same[0].instrument_id, "same units"
        if instrument_id is None:
            how = "new"
        else:
            taken.add(instrument_id)
        before = by_id.get(instrument_id or h.isin)
        preview.matches.append(
            HoldingMatch(
                h,
                instrument_id,
                how,
                symbol,
                before,
                before.asset_class if before else guess_asset_class(h.name),
            )
        )
    matched = {m.instrument_id or m.holding.isin for m in preview.matches}
    preview.dropped = [
        p
        for p in held
        if p.instrument_id not in matched and p.instrument_id != CASH_ID and p.quantity
    ]
    return preview


def classes_of(previews: list[PortfolioPreview]) -> dict[str, str]:
    return {m.holding.isin: m.asset_class for p in previews for m in p.matches}


def symbols_of(previews: list[PortfolioPreview]) -> dict[str, str]:
    return {m.holding.isin: m.symbol for p in previews for m in p.matches if m.symbol}
