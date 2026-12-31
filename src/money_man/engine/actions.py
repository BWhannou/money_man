"""The Finance screen's actions: what to do now, from the user's own rules and targets
(the reserve, later the budget and the goals). One shape for every action, so each slice of
Phase 5d adds its own; an action never picks an investment (docs/finance.md)."""

import calendar
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from ..models.money import amount_text
from .budget_plan import BudgetLine, total_is_over

SMALL_3A_ROOM = 100_00  # less room than this in the pillar 3a is not worth an action
URGENT_DAYS = 7  # an action due within a week is urgent


@dataclass(frozen=True)
class Action:
    key: str  # stable, e.g. "top-up"
    title: str  # what to do, with the amount and the date
    reason: str  # why
    screen: str  # where it is done (a page label)
    due: date | None = None
    amount_minor: int | None = None
    urgent: bool = False
    tab: str | None = None  # the Finance screen's tab, when it is done there


def ordered(actions: Iterable[Action]) -> list[Action]:
    """Urgent first, then by due date (no date last)."""
    return sorted(actions, key=lambda a: (not a.urgent, a.due or date.max, a.key))


def _chf(minor: int) -> str:
    return f"CHF {amount_text(minor, grouped=True)}"


def freedom_action(
    gap_minor: int, extra_per_year_minor: int, target: date, today: date
) -> Action | None:
    """Behind the Financial Freedom path in the Baseline: the yearly amount to add."""
    if gap_minor >= 0 or extra_per_year_minor <= 0:
        return None
    return Action(
        "freedom",
        f"Invest {_chf(extra_per_year_minor)} more a year to reach Financial Freedom by "
        f"{target:%d.%m.%Y}",
        f"At today's pace the counted accounts end {_chf(-gap_minor)} short of what they "
        "need on the target date (Baseline). Which investment is your choice.",
        "Finance",
        date(today.year, 12, 31),
        extra_per_year_minor,
        tab="Freedom",
    )


def over_budget_action(
    over: Sequence[BudgetLine], year: int, everyday: BudgetLine | None = None
) -> Action | None:
    """Categories of the budget well over their amount to date, the largest first; and the
    everyday spending as a whole, over even when no category stands out. One action."""
    whole = everyday if everyday and total_is_over(everyday) else None
    if not over and whole is None:
        return None
    months = (whole or over[0]).months_known
    names = ", ".join(f"{x.name} +{_chf(x.over_minor)}" for x in over)
    rest = 12 - months
    room = "; ".join(
        f"{x.name}: {_chf(x.over_minor)} too much, the trips planned included"
        if x.by_trip
        else f"{x.name}: {_chf(x.left_minor // rest)} a month left"
        if rest and x.left_minor > 0
        else f"{x.name}: the year's budget is used"
        for x in over
    )
    if whole is not None:
        travel = sum(x.over_minor for x in over if x.by_trip)
        reason = (
            f"To the end of {calendar.month_name[months]}: {_chf(whole.spent_minor)} spent, "
            f"{_chf(whole.to_date_minor)} budgeted."
        )
        if rest:
            reason += (
                f" To end the year on budget: {_chf(whole.left_a_month_minor or 0)} a month "
                f"instead of {_chf(whole.budget_minor // 12)}."
            )
        return Action(
            "budget",
            f"Slow down: the everyday spending is {_chf(whole.over_minor)} over the {year} budget",
            f"{reason} {room}." if room else reason,
            "Transactions",
            date(year, 12, 31),
            whole.over_minor + travel,
        )
    return Action(
        "budget",
        f"Slow down or change the {year} budget: {names}",
        f"Spent above the budget to the end of {calendar.month_name[months]}. To end the year "
        f"on budget: {room}.",
        "Transactions",
        date(year, 12, 31),
        sum(x.over_minor for x in over),
    )


def employer_limit_action(over_minor: int, share: float, limit: float) -> Action | None:
    """More employer shares than the user's own limit."""
    if over_minor <= 0:
        return None
    return Action(
        "risk-employer",
        f"UBS shares are {_chf(over_minor)} above your limit",
        f"They are {share * 100:.1f} % of net worth, your limit is {limit * 100:g} %. The Equity "
        "plan shows when shares are released; what to do with them is your choice.",
        "Equity plan",
        amount_minor=over_minor,
    )


def cash_limit_action(short_minor: int, covered: float, months: float) -> Action | None:
    """Less cash than the user's own minimum of months."""
    if short_minor <= 0:
        return None
    return Action(
        "risk-cash",
        f"Raise your cash by {_chf(short_minor)}",
        f"Cash and savings cover {covered:.1f} months of outflows, your minimum is {months:g}.",
        "Cash projection",
        amount_minor=short_minor,
    )


def pillar_3a_action(room_minor: int, saved_minor: int | None, today: date) -> Action | None:
    """In December: the pillar 3a room of the year still free."""
    if today.month != 12 or room_minor < SMALL_3A_ROOM:
        return None
    saved = f" It would save about {_chf(saved_minor)} of tax." if saved_minor else ""
    due = date(today.year, 12, 31)
    return Action(
        "tax-3a",
        f"Pillar 3a: {_chf(room_minor)} still free for {today.year}",
        f"It counts for {today.year} only if it arrives by 31 December.{saved} The money is "
        "locked until retirement, with few exceptions: paying it in is your choice.",
        "Finance",
        due,
        room_minor,
        (due - today).days <= URGENT_DAYS,
        tab="Tax",
    )


def declare_action(names: Sequence[str], today: date) -> Action | None:
    """From January to March: accounts the last return did not hold."""
    if today.month > 3 or not names:
        return None
    return Action(
        "tax-declare",
        f"Tax return {today.year - 1}: {len(names)} accounts were not in the last one",
        f"{', '.join(names)}. Check each with the list on the Finance screen.",
        "Finance",
        date(today.year, 3, 15),
        tab="Tax",
    )


def top_up_action(
    account: str,
    reserve_minor: int,
    lowest: tuple[date, int],
    first_below_reserve: tuple[date, int] | None,
    first_below_zero: date | None,
    today: date,
) -> Action | None:
    """The Cash projection's account falls below its reserve within its horizon: the top-up
    that keeps it above the reserve to the end (the lowest point back to the reserve), due
    before the first day below it. None when it stays above."""
    if first_below_reserve is None:
        return None
    needed = reserve_minor - lowest[1]
    if needed <= 0:
        return None
    day, short = first_below_reserve
    due = max(day, today)
    reason = f"It falls {_chf(short)} below its reserve ({_chf(reserve_minor)}) on {day:%d.%m.%Y}"
    if first_below_zero is not None:
        reason += (
            f", and below zero on {first_below_zero:%d.%m.%Y} (lowest -{_chf(-lowest[1])})"
            if lowest[1] < 0
            else f", and below zero on {first_below_zero:%d.%m.%Y}"
        )
    reason += ". The top-up keeps it above the reserve for the rest of the projection."
    return Action(
        "top-up",
        f"Top up {account}: {_chf(needed)} before {due:%d.%m.%Y}",
        reason,
        "Cash projection",
        due,
        needed,
        urgent=first_below_zero is not None or due <= today + timedelta(days=URGENT_DAYS),
    )
