"""A yearly goal in three lines (docs/goals.md): where it stands now, what is left to do until
31 December, and where the forecast lands."""

from ..engine.goals import AT_MOST, RATE_METRICS, Goal
from ..goal_board import Board, GoalLine
from .freedom_view import chf

INCREASES = ("net_worth_increase", "account_growth")  # shown with their sign
DONE = {  # what was done with the money
    "invested": "invested",
    "saved": "saved",
    "money_given": "gave",
    "investment_rate": "invested",
    "saving_rate": "saved",
    "spending_rate": "spent",
}
DO = {
    "invested": "invest",
    "saved": "save",
    "money_given": "give",
    "investment_rate": "invest",
    "saving_rate": "save",
    "spending_rate": "spend at most",
}


def share(value: int) -> str:
    """4000 -> 40 %, 3733 -> 37.3 %."""
    return f"{value / 100:.1f}".removesuffix(".0") + " %"


def amount(goal: Goal, value: int) -> str:
    return share(value) if goal.metric in RATE_METRICS else chf(value)


def gap_text(goal: Goal, gap: int) -> str:
    if goal.metric in RATE_METRICS:
        return f"{abs(gap) / 100:.1f}".removesuffix(".0") + " points"
    return chf(abs(gap))


def _about(goal: Goal, value: int) -> str:
    """A forecast is no exact figure: francs to the nearest ten."""
    if goal.metric in RATE_METRICS:
        return share(value)
    rounded = round(value, -3)
    return _change(rounded) if goal.metric in INCREASES else chf(rounded)


def _change(minor: int) -> str:
    return ("+" if minor >= 0 else "-") + chf(abs(minor))


def _target(goal: Goal) -> str:
    if goal.metric in RATE_METRICS:
        return f"{DO[goal.metric]} {share(goal.target_minor)} of your income"
    text = chf(goal.target_minor)
    if goal.metric == "spending_cap":
        return f"spend at most {text} a month"
    if goal.metric == "debt_balance":
        return f"at most {text}"
    if goal.metric in INCREASES:
        return f"+{text}"
    return text


def now(line: GoalLine, board: Board) -> str:
    goal, metric = line.goal, line.goal.metric
    if board.today.year < board.year:
        return f"the year starts on 1 January. Target: {_target(goal)}."
    if not line.started:
        return f"too early to judge {board.year}. Target: {_target(goal)}."
    if metric in RATE_METRICS:
        bound = "at most" if metric in AT_MOST else "expected:"
        return (
            f"so far, you {DONE[metric]} {share(line.actual_change)} of your income "
            f"({bound} {share(goal.target_minor)})."
        )
    if metric == "spending_cap":
        return (
            f"so far, you spent {chf(line.actual_change)} a month on average "
            f"(at most {chf(goal.target_minor)})."
        )
    expected = ""
    if line.expected_change is not None:
        expected = f" (expected: {chf(line.shown(line.expected_change))})"
    if metric in DONE:
        return f"so far, you {DONE[metric]} {chf(line.actual_change)}{expected}."
    what = {"net_worth": "your net worth", "debt_balance": "the debt"}.get(metric, "the balance")
    if line.is_level:
        return f"{what} is {chf(line.shown(line.actual_change))} on {line.as_of}{expected}."
    what = "your net worth" if metric == "net_worth_increase" else "the account"
    text = f"so far, {what} changed by {_change(line.actual_change)}{expected}"
    if line.saved is not None:
        kept = line.saved[0]
        text += (
            f": {_change(kept)} saved and invested, {_change(line.actual_change - kept)} "
            "from markets and the rest"
        )
    return text + "."


def to_do(line: GoalLine) -> str:
    metric = line.goal.metric
    until = "until 31 December, " if line.started else ""
    if not line.months_left:
        return "nothing: the year is over."
    if line.needed is None:
        return "no forecast of your income yet: make the monthly update first."
    if metric in RATE_METRICS:
        if metric in AT_MOST and line.needed < 0:
            return "out of reach: you already spent more than the year allows."
        if metric not in AT_MOST and line.needed <= 0:
            return "nothing more: what is done is enough for the year."
        if line.needed > 10000:
            return "out of reach: it takes more than all the income left this year."
        money = f", about {_about_month(line.needed_minor or 0)}"
        return f"{until}{DO[metric]} {share(line.needed)} of your estimated income{money}."
    if metric == "spending_cap":
        if line.needed < 0:
            return "out of reach: you already spent more than the year allows."
        return f"{until}spend at most {chf(line.needed)} a month."
    if metric == "debt_balance":
        if line.needed >= 0:
            return "nothing more: the debt is at its target."
        return f"{until}repay {chf(-line.needed)} a month."
    if line.needed <= 0:
        return "nothing more: the target is reached."
    if metric in DO:
        return f"{until}{DO[metric]} {chf(line.needed)} a month."
    who = "it needs" if metric.startswith("account") else "your net worth needs"
    how = "your money and the markets together"
    return f"{until}{who} +{chf(line.needed)} a month, {how}."


def _about_month(minor: int) -> str:
    return f"{chf(round(minor, -3))} a month"


def _basis(goal: Goal, board: Board) -> str:
    if goal.metric == "money_given" or goal.metric == "spending_cap" and goal.category:
        return "at the pace so far"
    if board.pace is None:
        return "with your recent spending"
    over = board.pace.over_budget
    return "at your current pace, above your budget" if over else "with your budget"


def forecast_text(line: GoalLine, board: Board) -> str:
    goal = line.goal
    if not line.months_left:
        return f"the year ended at {amount(goal, line.shown(line.actual_change))}."
    if line.landing is None:
        return "none yet for this goal."
    low, base, high = (
        line.shown(v) for v in (line.landing.low, line.landing.base, line.landing.high)
    )
    about = "" if goal.metric in RATE_METRICS else "about "
    text = f"{_basis(goal, board)}, you should land at {about}{_about(goal, base)} on 31 December"
    if high - low > board.tolerance * abs(line.target_change):
        text += f" ({_about(goal, low)} to {_about(goal, high)}, depending on the markets)"
    return text + "."


def three_lines(line: GoalLine, board: Board) -> list[str]:
    return [
        f"1. Now: {now(line, board)}",
        f"2. To do: {to_do(line)}",
        f"3. Forecast: {forecast_text(line, board)}",
    ]
