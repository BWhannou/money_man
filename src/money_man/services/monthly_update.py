"""Balances the app can compute, for the Monthly update."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from ..data.equity_import import INSTRUMENT_ID
from ..data.repository import Repository
from ..models.money import round_to_minor
from .investments import account_portfolios
from .real_estate import real_estate_summary


@dataclass(frozen=True)
class Suggestion:
    """A balance the app can compute, and how."""

    amount_minor: int
    source: str


def _price_note(price: Decimal, day: date | None) -> str:
    return f"CHF {price}" + (f" of {day}" if day else "")


def suggested_balances(repository: Repository, on: date | None = None) -> dict[str, Suggestion]:
    """Balances computed from what the app knows: investment positions at their latest
    prices, real-estate holdings and loans, and the employer shares still in the plan."""
    day = on or date.today()
    found: dict[str, Suggestion] = {}
    for portfolio in account_portfolios(repository):
        held = [p for p in portfolio.positions if p.quantity]
        priced = [p for p in held if p.price is not None]
        if priced and len(priced) == len(held):  # a missing price would understate it
            dates = [p.price_date for p in priced if p.price_date]
            source = f"{len(priced)} positions at their prices"
            found[portfolio.account_id] = Suggestion(
                portfolio.value_minor, source + (f" (latest {max(dates)})" if dates else "")
            )
    for view in real_estate_summary(repository, day):
        op = view.operation
        if op.value_chf_minor is not None:
            found[op.holding.account_id] = Suggestion(
                op.value_chf_minor, "holding value less haircut, at the EUR/CHF rate"
            )
        if op.loan is not None and op.loan_chf_minor is not None:
            found[op.loan.account_id] = Suggestion(op.loan_chf_minor, "loan schedule")
    account_id = repository.equity_account_id()
    quote = repository.latest_price(INSTRUMENT_ID)
    if account_id and quote:
        purchases, _ = repository.equity_plan()
        shares = sum(p.outstanding_quantity for p in purchases)
        found[account_id] = Suggestion(
            round_to_minor(quote[0] * shares)[0],
            f"{shares} shares in the plan at {_price_note(*quote)}",
        )
    return found
