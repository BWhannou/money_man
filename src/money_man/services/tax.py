"""The Finance screen's Tax section: the last return's figures, the room left this year and
the accounts to declare, from the balance sheet (docs/finance.md)."""

import json
from dataclasses import asdict, dataclass
from datetime import date

from ..data.repository import Repository
from ..engine.fixed_costs import SAVING
from ..engine.forecast import default_method
from ..engine.tax import (
    TaxReturn,
    already_saved,
    marginal_rate,
    max_3a_minor,
    saved_by,
    wealth_tax,
)
from ..models.account import AccountSide
from ..models.month import Month
from .risk import euro_accounts

RETURN_KEY = "tax.return"  # JSON, the TaxReturn typed by the user
ACCOUNTS_KEY = "tax.accounts"  # JSON {"declared": [ids], "documents": {id: text}}
EXAMPLES_MINOR = (5000_00, 10000_00, 20000_00)  # buy-ins shown, never advised
DOCUMENTS = {
    "cash": "Balance and interest",
    "savings": "Balance and interest",
    "investment": "The bank's tax report",
    "brokerage": "The bank's tax report",
    "employee_equity": "Plan's wealth tax statement",
    "private_equity": "Purchase deed and share certificate",
    "credit_card": "December statement",
}
TO_CONFIRM = "Treatment to confirm"


@dataclass(frozen=True)
class DeclaredAccount:
    account_id: str
    name: str
    amount_minor: int  # owned (+) or owed (-)
    group: str  # "In francs", "In euros" or "Debts"
    declared: bool | None  # in the last return; None: not ticked yet, or nothing there then
    new: bool  # nothing on it at the end of the return's year
    document: str


@dataclass(frozen=True)
class Saving:
    name: str
    paid_minor: int
    saved_minor: int
    next_year_minor: int
    room_minor: int | None


@dataclass(frozen=True)
class TaxView:
    day: date
    last: TaxReturn | None
    paid_3a_minor: int
    room_3a_minor: int
    accounts: tuple[DeclaredAccount, ...]
    retirement_minor: int  # pillar 2 and 3a: not declared
    ticked: bool  # the user has said what the last return held

    @property
    def year(self) -> int:
        return self.day.year

    @property
    def net_minor(self) -> int:
        return sum(a.amount_minor for a in self.accounts)

    @property
    def marginal(self) -> float | None:
        return marginal_rate(self.last, self.year) if self.last else None

    @property
    def wealth_tax_minor(self) -> int | None:
        return wealth_tax(self.year, self.net_minor, self.last.commune) if self.last else None

    @property
    def missing(self) -> tuple[DeclaredAccount, ...]:
        """Accounts the last return did not hold though they were not empty."""
        return tuple(a for a in self.accounts if a.declared is False)

    @property
    def savings(self) -> tuple[Saving, ...]:
        if self.last is None:
            return ()
        last, year = self.last, self.year
        paid = min(self.paid_3a_minor, max_3a_minor(year))
        found = [
            Saving(
                f"Pillar 3a in {year}",
                paid,
                already_saved(last, year, paid),
                already_saved(last, year + 1, paid),
                self.room_3a_minor,
            )
        ]
        room = last.buy_in_minor
        if room:
            found += [
                Saving(
                    "Pension fund buy-in, example",
                    x,
                    saved_by(last, year, x),
                    saved_by(last, year + 1, x),
                    room,
                )
                for x in EXAMPLES_MINOR
                if x <= room
            ]
        return tuple(found)


def tax_return(repository: Repository) -> TaxReturn | None:
    stored = repository.get_setting(RETURN_KEY)
    return TaxReturn(**json.loads(stored)) if stored else None


def save_tax_return(repository: Repository, last: TaxReturn) -> None:
    repository.set_setting(RETURN_KEY, json.dumps(asdict(last)))


def save_tax_accounts(
    repository: Repository, declared: set[str], documents: dict[str, str]
) -> None:
    value = {"declared": sorted(declared), "documents": documents}
    repository.set_setting(ACCOUNTS_KEY, json.dumps(value))


def tax_documents(repository: Repository) -> dict[str, str]:
    """The documents the user renamed, by account."""
    return json.loads(repository.get_setting(ACCOUNTS_KEY) or "{}").get("documents", {})


def paid_3a_minor(repository: Repository, year: int) -> int:
    """The year's planned pillar 3a payments: the fixed saving paid into a 3a account."""
    valuations = repository.account_valuations()
    accounts = {
        a.id
        for a in repository.list_accounts()
        if valuations.get(a.id, (default_method(a.account_type, a.name), None))[0] == "pension_3a"
    }
    return sum(
        cost.amount_minor
        for cost in repository.fixed_costs()
        if cost.kind == SAVING and cost.target_account_id in accounts
        for month in range(1, 13)
        if cost.due(Month(year, month))
    )


def tax_view(repository: Repository) -> TaxView | None:
    rows = repository.entry_rows()
    if not rows:
        return None
    day = max(r.snapshot_date for r in rows)
    latest = [r for r in rows if r.snapshot_date == day and r.amount_minor]
    last = tax_return(repository)
    stored = json.loads(repository.get_setting(ACCOUNTS_KEY) or "{}")
    documents: dict[str, str] = stored.get("documents", {})
    declared = set(stored.get("declared", []))

    # The accounts that held something on the last balance sheet of the return's year.
    held: set[str] | None = None
    if last is not None:
        closing = [r.snapshot_date for r in rows if r.snapshot_date.year <= last.year]
        if closing:
            held = {
                r.account_id for r in rows if r.snapshot_date == max(closing) and r.amount_minor
            }
    abroad = [h for h in repository.real_estate_holdings() if h.currency == "EUR"]
    euro = euro_accounts(repository) | {h.account_id for h in abroad}
    confirm = {h.account_id for h in abroad} | {h.loan_account_id for h in abroad}

    accounts: list[DeclaredAccount] = []
    for r in latest:
        if r.account_type == "retirement":
            continue
        debt = r.side == AccountSide.LIABILITY
        default = DOCUMENTS.get(r.account_type, "Balance on 31 December")
        new = held is not None and r.account_id not in held
        known = "declared" in stored and last is not None and not new
        accounts.append(
            DeclaredAccount(
                r.account_id,
                r.account_name,
                -r.amount_minor if debt else r.amount_minor,
                "Debts" if debt else "In euros" if r.account_id in euro else "In francs",
                r.account_id in declared if known else None,
                new,
                documents.get(r.account_id) or (TO_CONFIRM if r.account_id in confirm else default),
            )
        )
    order = ("In francs", "In euros", "Debts")
    accounts.sort(key=lambda a: order.index(a.group))
    paid = paid_3a_minor(repository, day.year)
    return TaxView(
        day,
        last,
        paid,
        max(0, max_3a_minor(day.year) - paid),
        tuple(accounts),
        sum(r.amount_minor for r in latest if r.account_type == "retirement"),
        "declared" in stored,
    )
