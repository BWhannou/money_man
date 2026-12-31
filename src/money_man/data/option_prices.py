"""Prices of listed UBS options, for the share price simulation (docs/share_simulation.md).

Eurex first: product UBSN, in CHF, the daily settlement price of every strike, read from the
JSON that eurex.com's own product page loads (no published API: it may change). Yahoo as the
fallback: the New York listing ``UBS``, in USD, the middle of bid and ask where both are
quoted. Only the product code and the expiry dates are sent.
"""

import json
import logging
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date, datetime

EUREX_URL = "https://www.eurex.com/api/v1/overallstatistics/55894"  # UBSN options
YAHOO_SYMBOL = "UBS"
SETTING_KEY = "share_simulation.options"  # JSON: the chains last fetched


@dataclass(frozen=True)
class OptionRow:
    strike: float
    call: float | None
    put: float | None


@dataclass(frozen=True)
class Chain:
    source: str  # "eurex" or "yahoo"
    as_of: date  # the business day of the prices
    expiry: date
    spot: float  # the share's close on that day, in the chain's currency
    currency: str
    rows: tuple[OptionRow, ...]


FetchChains = Callable[[list[date]], list[Chain] | None]


def first_expiry(expiries: list[date], target: date) -> date | None:
    """The first expiry on or after ``target``, else the last one."""
    after = [e for e in sorted(expiries) if e >= target]
    if after:
        return after[0]
    return max(expiries) if expiries else None


def _expiries(expiries: list[date], targets: list[date]) -> list[date]:
    return sorted({e for t in targets if (e := first_expiry(expiries, t)) is not None})


def _get_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (money-man)"})
    with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 (fixed host)
        return json.loads(response.read().decode("utf-8"))


def eurex_chains(targets: list[date], get: Callable[[str], dict] = _get_json) -> list[Chain] | None:
    """For each target date, the monthly expiry on or after it; None on any failure."""
    try:
        overview = get(f"{EUREX_URL}?filtertype=overview")
        header = overview["header"]
        as_of = datetime.strptime(header["tradingDates"][0][:10], "%d-%m-%Y").date()
        spot = float(header["underlyingClosingPrice"])
        expiries = [
            datetime.strptime(row["date"], "%Y%m%d").date()
            for row in overview["dataRows"]
            if row.get("contractType") == "M"
        ]
        chains = []
        for expiry in _expiries(expiries, targets):
            detail = get(
                f"{EUREX_URL}?filtertype=detail&productdate={expiry:%Y%m%d}"
                f"&busdate={as_of:%Y%m%d}&contracttype=M"
            )
            calls = {r["strike"]: r["dSettle"] for r in detail["dataRowsCall"] if r["dSettle"]}
            puts = {r["strike"]: r["dSettle"] for r in detail["dataRowsPut"] if r["dSettle"]}
            rows = tuple(
                OptionRow(float(k), calls.get(k), puts.get(k)) for k in sorted(calls | puts)
            )
            if rows:
                chains.append(Chain("eurex", as_of, expiry, round(spot, 4), "CHF", rows))
        return chains or None
    except Exception:  # network errors, a changed page: report nothing found
        return None


def yahoo_chains(targets: list[date]) -> list[Chain] | None:
    """The same from Yahoo (``UBS``, USD); None on any failure."""
    import yfinance as yf

    logging.getLogger("yfinance").setLevel(logging.CRITICAL)
    try:
        ticker = yf.Ticker(YAHOO_SYMBOL)
        spot = float(ticker.fast_info.last_price or 0)
        if spot <= 0:
            return None
        expiries = [date.fromisoformat(e) for e in ticker.options]
        chains = []
        for expiry in _expiries(expiries, targets):
            frames = ticker.option_chain(expiry.isoformat())

            def mids(frame) -> dict[float, float]:
                quoted = frame[(frame.bid > 0) & (frame.ask >= frame.bid)]
                return {
                    float(k): float((b + a) / 2)
                    for k, b, a in zip(quoted.strike, quoted.bid, quoted.ask, strict=True)
                }

            calls, puts = mids(frames.calls), mids(frames.puts)
            rows = tuple(OptionRow(k, calls.get(k), puts.get(k)) for k in sorted(calls | puts))
            if rows:
                chains.append(Chain("yahoo", date.today(), expiry, spot, "USD", rows))
        return chains or None
    except Exception:
        return None


def fetch_chains(
    targets: list[date], eurex: FetchChains = eurex_chains, yahoo: FetchChains = yahoo_chains
) -> list[Chain] | None:
    return eurex(targets) or yahoo(targets)


def chains_to_json(chains: list[Chain], fetched_on: date) -> str:
    return json.dumps(
        {
            "fetched_on": fetched_on.isoformat(),
            "chains": [
                {**asdict(c), "as_of": c.as_of.isoformat(), "expiry": c.expiry.isoformat()}
                for c in chains
            ],
        }
    )


def chains_from_json(text: str | None) -> tuple[list[Chain], date | None]:
    if not text:
        return [], None
    data = json.loads(text)
    chains = [
        Chain(
            c["source"],
            date.fromisoformat(c["as_of"]),
            date.fromisoformat(c["expiry"]),
            float(c["spot"]),
            c["currency"],
            tuple(OptionRow(r["strike"], r["call"], r["put"]) for r in c["rows"]),
        )
        for c in data["chains"]
    ]
    return chains, date.fromisoformat(data["fetched_on"])
