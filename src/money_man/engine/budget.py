"""Monthly income, expenses, saving rate, and budget versus actual (ROADMAP.md Phase 3).

Every transaction of a month lands in exactly one bucket, so the month reconciles:

    income - expenses + transfers + excluded = sum of signed transactions

- transfer: linked to a transfer between own accounts; never income or expense;
- excluded: marked as neither (a currency exchange inside an account);
- income: in an income category, or uncategorized money in;
- expense: in an expense category, or uncategorized money out.

A refund (money in, expense category) lowers that category's spending; a reversal in an income
category lowers income.

Saving rate = (income - expenses) / income. Investment rate = transfers that month from cash or
savings accounts into investment, pension, or employer-share accounts, divided by income.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal

from ..models.month import month_text

INVESTMENT_TYPES = frozenset({"investment", "brokerage", "retirement", "employee_equity"})
SPENDING_TYPES = frozenset({"cash", "savings", "credit_card"})


@dataclass(frozen=True)
class TransactionRow:
    id: str
    account_id: str
    transaction_date: date
    amount_minor: int
    direction: str  # inflow or outflow
    description: str
    counterparty: str | None = None
    source_category: str | None = None
    category_id: str | None = None
    category_kind: str | None = None
    transfer_id: str | None = None
    excluded: bool = False
    import_batch_id: str | None = None
    note: str | None = None
    trip_id: str | None = None
    trip_by_hand: bool = False  # the user settled this line: its trip, or its category
    original: str | None = None  # the amount before its conversion to CHF
    project_id: str | None = None
    payment_id: str | None = None  # the project's planned payment it takes the place of

    @property
    def signed_minor(self) -> int:
        return self.amount_minor if self.direction == "inflow" else -self.amount_minor

    @property
    def bucket(self) -> str:
        if self.transfer_id:
            return "transfer"
        if self.excluded:
            return "excluded"
        if self.category_kind in ("income", "expense"):
            return self.category_kind
        return "income" if self.direction == "inflow" else "expense"


@dataclass(frozen=True)
class RuleSpec:
    match_field: str  # description or source_category
    pattern: str  # lower case
    category_id: str


def match_category(
    rules: Sequence[RuleSpec],
    description: str,
    counterparty: str | None,
    source_category: str | None,
) -> str | None:
    """Description rules (text contained in merchant or description) win over bank-category
    rules (exact match); among description rules the longest pattern wins."""
    text = f"{counterparty or ''} {description}".lower()
    by_text = [r for r in rules if r.match_field == "description" and r.pattern in text]
    if by_text:
        return max(by_text, key=lambda r: len(r.pattern)).category_id
    bank = (source_category or "").strip().lower()
    for rule in rules:
        if rule.match_field == "source_category" and rule.pattern == bank:
            return rule.category_id
    return None


def month_of(day: date) -> str:
    return month_text(day)


def budget_for_month(budgets: Iterable[tuple[str, str, int]], month: str) -> dict[str, int]:
    """(category_id, from_month, amount) rows -> the budget in force for ``month``: the latest
    row on or before it."""
    current: dict[str, tuple[str, int]] = {}
    for category_id, start, amount in budgets:
        if start <= month and (category_id not in current or start > current[category_id][0]):
            current[category_id] = (start, amount)
    return {category_id: amount for category_id, (_, amount) in current.items()}


@dataclass(frozen=True)
class CategoryLine:
    category_id: str | None  # None: uncategorized
    name: str
    kind: str
    budget_minor: int | None
    actual_minor: int  # income received or money spent, positive in the usual case
    count: int

    @property
    def remaining_minor(self) -> int | None:
        return None if self.budget_minor is None else self.budget_minor - self.actual_minor


@dataclass(frozen=True)
class MonthSummary:
    month: str
    income_minor: int
    expense_minor: int
    transfer_net_minor: int
    excluded_net_minor: int
    invested_minor: int
    lines: tuple[CategoryLine, ...]
    uncategorized: int
    transaction_count: int

    @property
    def saving_minor(self) -> int:
        return self.income_minor - self.expense_minor

    @property
    def saving_rate(self) -> Decimal | None:
        return _rate(self.saving_minor, self.income_minor)

    @property
    def investment_rate(self) -> Decimal | None:
        return _rate(self.invested_minor, self.income_minor)

    @property
    def budget_income_minor(self) -> int:
        return sum(line.budget_minor or 0 for line in self.lines if line.kind == "income")

    @property
    def budget_expense_minor(self) -> int:
        return sum(line.budget_minor or 0 for line in self.lines if line.kind == "expense")


def _rate(part: int, whole: int) -> Decimal | None:
    if whole <= 0:
        return None
    return (Decimal(part) / Decimal(whole)).quantize(Decimal("0.0001"), ROUND_HALF_EVEN)


@dataclass(frozen=True)
class TransferMove:
    transfer_date: date
    from_type: str
    to_type: str
    amount_minor: int


def monthly_summary(
    month: str,
    transactions: Iterable[TransactionRow],
    categories: Mapping[str, tuple[str, str]],  # id -> (name, kind)
    budgets: Iterable[tuple[str, str, int]] = (),
    transfers: Iterable[TransferMove] = (),
) -> MonthSummary:
    rows = [t for t in transactions if month_of(t.transaction_date) == month]
    budget = budget_for_month(budgets, month)
    actual: dict[str | None, list[int]] = {}
    totals = {"income": 0, "expense": 0, "transfer": 0, "excluded": 0}
    uncategorized = 0
    for t in rows:
        bucket = t.bucket
        if bucket in ("transfer", "excluded"):
            totals[bucket] += t.signed_minor
            continue
        amount = t.signed_minor if bucket == "income" else -t.signed_minor
        totals[bucket] += amount
        key = t.category_id if t.category_kind else None
        if key is None:
            uncategorized += 1
            key_name = f"uncategorized-{bucket}"
            entry = actual.setdefault(key_name, [0, 0])
        else:
            entry = actual.setdefault(key, [0, 0])
        entry[0] += amount
        entry[1] += 1

    lines: list[CategoryLine] = []
    for category_id, (name, kind) in sorted(categories.items(), key=lambda c: c[1][0].lower()):
        amount, count = actual.get(category_id, [0, 0])
        if count or category_id in budget:
            lines.append(
                CategoryLine(category_id, name, kind, budget.get(category_id), amount, count)
            )
    for kind, label in (("income", "Uncategorized income"), ("expense", "Uncategorized spending")):
        amount, count = actual.get(f"uncategorized-{kind}", [0, 0])
        if count:
            lines.append(CategoryLine(None, label, kind, None, amount, count))

    invested = sum(
        move.amount_minor
        for move in transfers
        if month_of(move.transfer_date) == month
        and move.from_type in SPENDING_TYPES
        and move.to_type in INVESTMENT_TYPES
    )
    return MonthSummary(
        month=month,
        income_minor=totals["income"],
        expense_minor=totals["expense"],
        transfer_net_minor=totals["transfer"],
        excluded_net_minor=totals["excluded"],
        invested_minor=invested,
        lines=tuple(lines),
        uncategorized=uncategorized,
        transaction_count=len(rows),
    )
