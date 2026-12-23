"""The structure of the balance sheet, for the Overview charts.

Accounts are grouped into categories by account type (fixed order, so a category keeps its
colour). From the balance snapshots:

- composition: per snapshot, the CHF total of each asset and liability category;
- yearly changes: per calendar year, how much each category added to (or took from) net
  worth, from the last snapshot of the previous year (or the first snapshot) to the last
  snapshot of the year. A liability that grows reduces net worth;
- liquidity: how soon the assets could be used;
- allocation: what the assets are invested in, looking through investment positions;
- ratios.

Amounts are integer centimes. Without valuation models (Phase 5) a change cannot be split
into saving and market movement; the yearly change shows where it happened.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal

from ..data.repository import EntryRow
from ..models.account import AccountSide

ASSET_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("cash", "Cash"),
    ("savings", "Savings"),
    ("investment", "Investments"),
    ("employee_equity", "Employer shares"),
    ("retirement", "Pension"),
    ("real_estate", "Real estate"),
    ("private_equity", "Private equity"),
    ("other_asset", "Other assets"),
)
LIABILITY_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("loans", "Loans"),
    ("credit_card", "Credit cards"),
    ("other_debt", "Other debts"),
)
LABELS: dict[str, str] = dict(ASSET_CATEGORIES + LIABILITY_CATEGORIES)
_ASSET_TYPES = {
    "cash": "cash",
    "savings": "savings",
    "investment": "investment",
    "brokerage": "investment",
    "employee_equity": "employee_equity",
    "retirement": "retirement",
    "real_estate": "real_estate",
    "private_equity": "private_equity",
}
_LIABILITY_TYPES = {"mortgage": "loans", "loan": "loans", "credit_card": "credit_card"}
_RATIO = Decimal("0.0001")


def category(side: AccountSide, account_type: str) -> str:
    if side == AccountSide.ASSET:
        return _ASSET_TYPES.get(account_type, "other_asset")
    return _LIABILITY_TYPES.get(account_type, "other_debt")


def ratio(part: int, whole: int) -> Decimal | None:
    if whole <= 0:
        return None
    return (Decimal(part) / Decimal(whole)).quantize(_RATIO, ROUND_HALF_EVEN)


@dataclass(frozen=True)
class Composition:
    snapshot_date: date
    assets: dict[str, int]  # category -> centimes (only categories with a balance)
    liabilities: dict[str, int]

    @property
    def assets_minor(self) -> int:
        return sum(self.assets.values())

    @property
    def liabilities_minor(self) -> int:
        return sum(self.liabilities.values())

    @property
    def net_worth_minor(self) -> int:
        return self.assets_minor - self.liabilities_minor

    def amount(self, key: str) -> int:
        return self.assets.get(key, self.liabilities.get(key, 0))


def composition_history(rows: Iterable[EntryRow]) -> list[Composition]:
    by_date: dict[date, tuple[dict[str, int], dict[str, int]]] = {}
    for row in rows:
        assets, liabilities = by_date.setdefault(row.snapshot_date, ({}, {}))
        key = category(row.side, row.account_type)
        target = assets if row.side == AccountSide.ASSET else liabilities
        target[key] = target.get(key, 0) + row.amount_minor
    return [
        Composition(day, _nonzero(assets), _nonzero(liabilities))
        for day, (assets, liabilities) in sorted(by_date.items())
    ]


def _nonzero(values: dict[str, int]) -> dict[str, int]:
    return {k: v for k, v in values.items() if v}


@dataclass(frozen=True)
class YearChange:
    year: int
    start: date
    end: date
    changes: dict[str, int]  # category -> effect on net worth (liabilities: minus their change)

    @property
    def net_minor(self) -> int:
        return sum(self.changes.values())

    @property
    def partial(self) -> bool:
        """The year starts at its first snapshot (no snapshot before it)."""
        return self.start.year == self.year


def yearly_changes(history: Sequence[Composition]) -> list[YearChange]:
    if len(history) < 2:
        return []
    results = []
    for year in sorted({c.snapshot_date.year for c in history}):
        before = [c for c in history if c.snapshot_date.year < year]
        within = [c for c in history if c.snapshot_date.year == year]
        start = before[-1] if before else within[0]
        end = within[-1]
        if end.snapshot_date == start.snapshot_date:
            continue
        keys = set(start.assets) | set(end.assets) | set(start.liabilities) | set(end.liabilities)
        changes = {}
        for key in keys:
            delta = end.amount(key) - start.amount(key)
            if key in dict(LIABILITY_CATEGORIES):
                delta = -delta
            if delta:
                changes[key] = delta
        results.append(YearChange(year, start.snapshot_date, end.snapshot_date, changes))
    return results


@dataclass(frozen=True)
class Bucket:
    key: str
    label: str
    amount_minor: int
    detail: str
    parts: tuple[tuple[str, int], ...] = ()


def liquidity(
    latest: Composition,
    restricted: Sequence[tuple[date, int]] = (),
) -> list[Bucket]:
    """Assets by how soon they could be used.

    ``restricted``: employer shares that cannot be sold yet, (release date, CHF value); they
    are taken out of the employer-shares balance, up to that balance. The rest of that
    balance counts as released shares, sellable within days.
    """
    a = latest.assets
    employer = a.get("employee_equity", 0)
    wanted = sum(value for _, value in restricted)
    # The restricted shares are valued at the plan's latest price, the balance at its own
    # date: within 5 % (or above), the whole balance is restricted, split pro rata.
    scale = Decimal(1)
    if wanted > 0 and wanted * 100 >= employer * 95:
        scale = Decimal(employer) / Decimal(wanted)
    locked: list[tuple[str, int]] = []
    remaining = employer
    for day, value in sorted(restricted):
        part = min(int(Decimal(value) * scale), remaining)
        if part > 0:
            locked.append((f"until {day}", part))
            remaining -= part
    if locked and scale != 1 and remaining < len(locked):  # rounding: give it to the last
        locked[-1] = (locked[-1][0], locked[-1][1] + remaining)
        remaining = 0
    locked_total = employer - remaining
    now = a.get("cash", 0) + a.get("savings", 0)
    days = a.get("investment", 0) + remaining
    private = a.get("private_equity", 0)
    illiquid = a.get("real_estate", 0) + private + a.get("other_asset", 0)
    buckets = [
        Bucket("now", "Available now", now, "cash and savings accounts"),
        Bucket(
            "days",
            "Sellable within days",
            days,
            "investment accounts" + (" and released employer shares" if remaining else ""),
        ),
        Bucket(
            "restricted",
            "Restricted until a date",
            locked_total,
            "employer shares still restricted",
            tuple(locked),
        ),
        Bucket("pension", "Pension", a.get("retirement", 0), "locked until retirement"),
        Bucket(
            "illiquid",
            "Illiquid",
            illiquid,
            "real estate: selling takes months"
            + ("; private equity: no market until an exit" if private else ""),
        ),
    ]
    return buckets


# Families of the allocation, each line belongs to one (the Overview groups by them).
STOCKS, REAL_ESTATE, PRIVATE_EQUITY, PENSION, CASH, BONDS, OTHER = (
    "Stocks",
    "Real estate",
    "Private equity",
    "Pension, mix not known",
    "Cash and savings",
    "Bonds",
    "Other",
)


def asset_family(asset_class: str) -> str:
    """The family of a position's asset class (free text: "Global stocks", "Crypto")."""
    text = asset_class.lower()
    if "stock" in text or "equit" in text or "share" in text:
        return STOCKS
    if "real estate" in text or "reit" in text:
        return REAL_ESTATE
    if "bond" in text:
        return BONDS
    if "cash" in text or "money market" in text:
        return CASH
    return OTHER


@dataclass(frozen=True)
class AllocationLine:
    label: str
    amount_minor: int
    detail: str = ""
    family: str = OTHER
    pension_minor: int = 0  # the part held in pension accounts (pillar 3a funds)


def allocation(
    account_types: Mapping[str, tuple[AccountSide, str]],
    balances: Mapping[str, int],
    positions: Mapping[str, Sequence[tuple[str, int]]],
    names: Mapping[str, str] | None = None,
) -> list[AllocationLine]:
    """Assets by what they hold, largest first; the lines add up to the assets.

    ``balances``: each account's amount in the latest snapshot. ``positions``: per investment
    or pension account, (asset class, CHF value) of its positions (a mixed fund already
    split by its factsheet). Those accounts are split by asset class (scaled down to the
    balance if the prices are newer; any rest stays "not itemised"); other investment
    accounts are "not itemised", and a pension account without positions is a line of its
    own (named from ``names``) under "Pension, mix not known".
    """
    totals: dict[str, int] = {}
    details: dict[str, str] = {}
    families: dict[str, str] = {}
    pension: dict[str, int] = {}

    def add(
        label: str, amount: int, detail: str = "", family: str = OTHER, in_pension: bool = False
    ) -> None:
        if amount:
            totals[label] = totals.get(label, 0) + amount
            families.setdefault(label, family)
            if detail:
                details.setdefault(label, detail)
            if in_pension:
                pension[label] = pension.get(label, 0) + amount

    def itemise(account_id: str, amount: int, in_pension: bool) -> None:
        held = [(c, v) for c, v in positions.get(account_id, ()) if v > 0]
        total = sum(v for _, v in held)
        if total > amount:  # prices newer than the balance: scale to the balance
            held = [(c, v * amount // total) for c, v in held]
            held[0] = (held[0][0], held[0][1] + amount - sum(v for _, v in held))
        for asset_class, value in held:
            text = asset_class.lower()
            label = (
                "Real estate funds"
                if text == "real estate"
                else "Cash in funds"
                if text == "cash"
                else asset_class
            )
            add(label, value, "investment positions", asset_family(asset_class), in_pension)
        rest = amount - sum(v for _, v in held)
        add("Investments not itemised", rest, "accounts without positions", OTHER, in_pension)

    for account_id, amount in balances.items():
        side, account_type = account_types[account_id]
        if side != AccountSide.ASSET or not amount:
            continue
        key = category(side, account_type)
        if key in ("cash", "savings"):
            add("Cash and savings", amount, "bank accounts", CASH)
        elif key == "investment":
            itemise(account_id, amount, False)
        elif key == "employee_equity":
            add("Employer shares", amount, "a single stock", STOCKS)
        elif key == "retirement":
            if any(v > 0 for _, v in positions.get(account_id, ())):
                itemise(account_id, amount, True)
            else:
                name = (names or {}).get(account_id, "Pension funds")
                add(name, amount, "holdings not known", PENSION)
        elif key == "real_estate":
            add("Real estate (direct)", amount, "SCPI and crowdfunding", REAL_ESTATE)
        elif key == "private_equity":
            add("Private equity", amount, "unlisted shares, at cost", PRIVATE_EQUITY)
        else:
            add("Other assets", amount)
    return sorted(
        (
            AllocationLine(
                label, amount, details.get(label, ""), families[label], pension.get(label, 0)
            )
            for label, amount in totals.items()
        ),
        key=lambda line: -line.amount_minor,
    )


@dataclass(frozen=True)
class Ratios:
    debt_to_assets: Decimal | None
    loan_to_value: Decimal | None  # loans / real estate
    # (cash + savings - credit cards) / one month of outflows (the Cash projection's reserve)
    liquid_months: Decimal | None
    monthly_outflows_minor: int | None
    employer_share: Decimal | None  # employer shares / net worth
    liquid_share: Decimal | None  # available now or within days / assets
    notes: list[str] = field(default_factory=list)


def ratios(
    latest: Composition,
    buckets: Sequence[Bucket],
    monthly_outflows_minor: int | None,
) -> Ratios:
    a, liab = latest.assets, latest.liabilities
    liquid = sum(b.amount_minor for b in buckets if b.key in ("now", "days"))
    months = None
    if monthly_outflows_minor:
        reserve = a.get("cash", 0) + a.get("savings", 0) - liab.get("credit_card", 0)
        months = (Decimal(reserve) / monthly_outflows_minor).quantize(
            Decimal("0.1"), ROUND_HALF_EVEN
        )
    return Ratios(
        debt_to_assets=ratio(latest.liabilities_minor, latest.assets_minor),
        loan_to_value=ratio(liab.get("loans", 0), a.get("real_estate", 0))
        if liab.get("loans")
        else None,
        liquid_months=months,
        monthly_outflows_minor=monthly_outflows_minor or None,
        employer_share=ratio(a.get("employee_equity", 0), latest.net_worth_minor),
        liquid_share=ratio(liquid, latest.assets_minor),
    )


# The waterfall of what is owned and owed: account groups (as on the Balance sheet), assets
# in this order, then debts in this order; a group not listed follows, by name.
CHECKING_SAVING = "Checking + saving"
GROUP_MERGE = {"Checking Accounts": CHECKING_SAVING, "Saving Accounts": CHECKING_SAVING}
ASSET_GROUP_ORDER = (
    CHECKING_SAVING,
    "Investment Accounts",
    "Retirement Accounts",
    "Family Accounts",
    "Real Estate",
)
LIABILITY_GROUP_ORDER = ("Credit Cards", "Mortgage Loan")
NO_GROUP = {AccountSide.ASSET: "Other assets", AccountSide.LIABILITY: "Other debts"}


@dataclass(frozen=True)
class GroupAmount:
    side: AccountSide
    name: str
    amount_minor: int


def account_groups(rows: Iterable[EntryRow], on: date) -> list[GroupAmount]:
    """The balances of ``on`` summed by account group: assets first, then debts, each in
    the order above. Empty groups are left out."""
    totals: dict[tuple[AccountSide, str], int] = {}
    for row in rows:
        if row.snapshot_date != on:
            continue
        name = GROUP_MERGE.get(row.group_name, row.group_name) or NO_GROUP[row.side]
        key = (row.side, name)
        totals[key] = totals.get(key, 0) + row.amount_minor

    def rank(key: tuple[AccountSide, str]) -> tuple[int, int, str]:
        side, name = key
        order = ASSET_GROUP_ORDER if side == AccountSide.ASSET else LIABILITY_GROUP_ORDER
        position = order.index(name) if name in order else len(order)
        return (0 if side == AccountSide.ASSET else 1, position, name)

    return [
        GroupAmount(side, name, totals[side, name])
        for side, name in sorted(totals, key=rank)
        if totals[side, name]
    ]
