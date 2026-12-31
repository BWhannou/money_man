"""Latest prices from Yahoo Finance (the ``yfinance`` library), converted to CHF.

Only ticker symbols are sent to Yahoo: no quantity, account or personal data. Each instrument
keeps the Yahoo symbol it was found under (``instruments.quote_symbol``). Without one, the
SIX listing ``<ID>.SW`` is tried before the bare ``<ID>``: a bare European ETF ticker can
be an unrelated US security on Yahoo (``NUCL`` is). FX instruments such as ``EURCHF`` use
``EURCHF=X``. The preview shows Yahoo's name for each match, to be checked before saving.

A quote in another currency is converted with Yahoo's ``<CUR>CHF=X`` rate of the same fetch;
a quote in pence (``GBp``) is divided by 100 first.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from ..models.month import month_text

PRICE_PLACES = Decimal("0.000001")
SOURCE = "yahoo"


@dataclass(frozen=True)
class Quote:
    symbol: str
    name: str
    currency: str
    price: Decimal
    day: date


Fetch = Callable[[str], Quote | None]


@dataclass(frozen=True)
class InstrumentRef:
    id: str
    name: str
    instrument_type: str | None
    quote_symbol: str | None
    previous: Decimal | None  # latest stored price (CHF)
    previous_date: date | None


@dataclass(frozen=True)
class PriceUpdate:
    instrument: InstrumentRef
    quote: Quote
    fx_rate: Decimal  # CHF per unit of the quote currency (1 for CHF)
    chf_price: Decimal

    @property
    def change(self) -> Decimal | None:
        previous = self.instrument.previous
        if not previous:
            return None
        return self.chf_price / previous - 1


@dataclass
class PriceFetch:
    updates: list[PriceUpdate] = field(default_factory=list)
    missing: list[tuple[InstrumentRef, list[str]]] = field(default_factory=list)  # symbols tried

    def warnings(self, threshold: Decimal = Decimal("0.15")) -> list[str]:
        """Large moves: often a wrong match (another listing, currency or share class)."""
        return [
            f"{u.instrument.id}: {u.change:+.1%} since {u.instrument.previous_date}; "
            f"check that {u.quote.symbol} ({u.quote.name}) is the right listing."
            for u in self.updates
            if u.change is not None and abs(u.change) > threshold
        ]


def candidate_symbols(instrument: InstrumentRef) -> list[str]:
    if instrument.quote_symbol:
        return [instrument.quote_symbol]
    if (instrument.instrument_type or "").upper() == "FX":
        return [f"{instrument.id}=X"]
    return [f"{instrument.id}.SW", instrument.id]


def _normalise(quote: Quote) -> Quote:
    if quote.currency == "GBp":
        return Quote(quote.symbol, quote.name, "GBP", quote.price / 100, quote.day)
    return quote


def stage_prices(instruments: list[InstrumentRef], fetch: Fetch) -> PriceFetch:
    """Fetch each instrument's latest close and convert it to CHF (nothing is written)."""
    result = PriceFetch()
    rates: dict[str, Decimal | None] = {"CHF": Decimal(1)}
    for instrument in instruments:
        tried = candidate_symbols(instrument)
        quote = next((q for q in map(fetch, tried) if q is not None), None)
        if quote is None:
            result.missing.append((instrument, tried))
            continue
        quote = _normalise(quote)
        currency = quote.currency.upper()
        if currency not in rates:
            fx = fetch(f"{currency}CHF=X")
            rates[currency] = fx.price if fx is not None else None
        rate = rates[currency]
        if rate is None:
            result.missing.append((instrument, [*tried, f"{currency}CHF=X"]))
            continue
        result.updates.append(
            PriceUpdate(instrument, quote, rate, (quote.price * rate).quantize(PRICE_PLACES))
        )
    return result


def yahoo_quote(symbol: str) -> Quote | None:
    """The latest daily close of ``symbol`` on Yahoo Finance, or None if not found."""
    import yfinance as yf  # imported here: only needed when fetching

    logging.getLogger("yfinance").setLevel(logging.CRITICAL)  # not-found symbols are expected
    try:
        ticker = yf.Ticker(symbol)
        history = ticker.history(period="7d", auto_adjust=False)
        if history.empty:
            return None
        close = history["Close"].dropna()
        if close.empty:
            return None
        currency = str(ticker.fast_info.get("currency") or "")
        try:
            name = str(ticker.info.get("shortName") or ticker.info.get("longName") or "")
        except Exception:  # the name is only shown; a failed lookup is not an error
            name = ""
        day = date.fromisoformat(str(close.index[-1])[:10])  # a pandas Timestamp
        return Quote(symbol, name, currency, Decimal(repr(float(close.iloc[-1]))), day)
    except Exception:  # network errors, Yahoo changes: report the symbol as not found
        return None


def yahoo_isin_symbol(isin: str) -> str | None:
    """The Yahoo symbol Yahoo's search gives for an ISIN (its first match), or None."""
    import yfinance as yf

    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    try:
        quotes = yf.Search(isin, max_results=3).quotes
    except Exception:  # network errors, Yahoo changes: not found
        return None
    for quote in quotes:
        symbol = quote.get("symbol")
        if symbol:
            return str(symbol).upper()
    return None


# --- Price history (month-end closes) ------------------------------------------------------

HISTORY_SOURCE = "yahoo-history"
HISTORY_YEARS = 5


@dataclass(frozen=True)
class History:
    symbol: str
    currency: str
    closes: tuple[tuple[date, Decimal], ...]  # the last close of each month, oldest first


FetchHistory = Callable[[str], History | None]


@dataclass(frozen=True)
class HistoryPrice:
    instrument_id: str
    day: date
    chf_price: Decimal
    quote_price: Decimal
    currency: str


@dataclass
class HistoryFetch:
    prices: list[HistoryPrice] = field(default_factory=list)
    missing: list[tuple[InstrumentRef, list[str]]] = field(default_factory=list)


def month_ends(daily: list[tuple[date, Decimal]]) -> tuple[tuple[date, Decimal], ...]:
    """The last close of each month, oldest first."""
    last: dict[str, tuple[date, Decimal]] = {}
    for day, close in sorted(daily):
        last[month_text(day)] = (day, close)
    return tuple(last[month] for month in sorted(last))


def stage_history(instruments: list[InstrumentRef], fetch: FetchHistory) -> HistoryFetch:
    """Month-end closes in CHF: a foreign quote is converted with the same month's
    ``<CUR>CHF=X`` close (nothing is written)."""
    result = HistoryFetch()
    rates: dict[str, dict[str, Decimal] | None] = {}
    for instrument in instruments:
        if (instrument.instrument_type or "").upper() == "FX":
            continue  # FX history is only used to convert
        tried = candidate_symbols(instrument)
        history = next((h for h in map(fetch, tried) if h is not None and h.closes), None)
        if history is None:
            result.missing.append((instrument, tried))
            continue
        currency, divisor = history.currency.upper(), Decimal(1)
        if history.currency == "GBp":
            currency, divisor = "GBP", Decimal(100)
        if currency != "CHF" and currency not in rates:
            fx = fetch(f"{currency}CHF=X")
            rates[currency] = {month_text(day): close for day, close in fx.closes} if fx else None
        monthly = rates.get(currency) if currency != "CHF" else None
        if currency != "CHF" and monthly is None:
            result.missing.append((instrument, [*tried, f"{currency}CHF=X"]))
            continue
        for day, close in history.closes:
            quote = close / divisor
            rate = Decimal(1) if monthly is None else monthly.get(month_text(day))
            if rate is None:
                continue
            result.prices.append(
                HistoryPrice(
                    instrument.id,
                    day,
                    (quote * rate).quantize(PRICE_PLACES),
                    quote,
                    currency,
                )
            )
    return result


def yahoo_history(symbol: str, years: int = HISTORY_YEARS) -> History | None:
    """Month-end closes of ``symbol`` over the last ``years`` years, or None if not found."""
    import yfinance as yf

    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    try:
        ticker = yf.Ticker(symbol)
        frame = ticker.history(period=f"{years}y", interval="1d", auto_adjust=False)
        if frame.empty:
            return None
        close = frame["Close"].dropna()
        values: list[float] = close.tolist()
        daily = [
            (date.fromisoformat(str(index)[:10]), Decimal(repr(value)))
            for index, value in zip(close.index, values, strict=True)
        ]
        currency = str(ticker.fast_info.get("currency") or "")
        return History(symbol, currency, month_ends(daily))
    except Exception:  # network errors, Yahoo changes: report the symbol as not found
        return None


# --- Long monthly series (employer-share risk, docs/employer_risk.md) --------------------------

MonthlyRows = list[tuple[str, Decimal]]
FetchMonthly = Callable[[str, str], MonthlyRows | None]

# series name -> (Yahoo symbol, column): only these symbols are sent.
PRICE_SERIES = "UBSG price"  # the price without dividends
RISK_SERIES = {
    "UBSG total return": ("UBSG.SW", "Adj Close"),  # CHF, dividends reinvested
    "UBSG price": ("UBSG.SW", "Close"),  # without the dividends: measures their yield
    "MSCI World (USD)": ("^990100-USD-STRD", "Close"),  # the price index
    "USD/CHF": ("CHF=X", "Close"),
    "URTH total return": ("URTH", "Adj Close"),  # an MSCI World ETF: measures the dividends
}


def yahoo_monthly(symbol: str, column: str) -> MonthlyRows | None:
    """Monthly values of ``symbol`` over its whole history (``Close`` or ``Adj Close``), or
    None if not found."""
    import yfinance as yf

    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    try:
        frame = yf.Ticker(symbol).history(period="max", interval="1mo", auto_adjust=False)
        if frame.empty or column not in frame:
            return None
        values = frame[column].dropna()
        found: list[float] = values.tolist()
        return [
            (str(index)[:7], Decimal(repr(value)))
            for index, value in zip(values.index, found, strict=True)
            if value > 0
        ]
    except Exception:  # network errors, Yahoo changes: report the series as not found
        return None
