"""The Finance screen's actions (Phase 5d, slice 1): hand-calculated cases."""

from datetime import date

from money_man.engine.actions import Action, ordered, top_up_action

TODAY = date(2026, 12, 21)


def test_top_up_covers_the_lowest_point_and_is_due_before_the_first_day_below() -> None:
    # Reserve 6'078.70; the balance falls 3'353.51 below it on 23.12 and to -1'659.96 on
    # 15.01: the top-up is 6'078.70 + 1'659.96 = 7'738.66, due on 23.12, urgent.
    action = top_up_action(
        "Cash account",
        607870,
        (date(2027, 1, 15), -165996),
        (date(2026, 12, 23), 335351),
        date(2027, 1, 15),
        TODAY,
    )
    assert action is not None
    assert action.amount_minor == 773866 and action.due == date(2026, 12, 23)
    assert action.title == "Top up Cash account: CHF 7'738.66 before 23.12.2026"
    assert "below zero on 15.01.2027 (lowest -CHF 1'659.96)" in action.reason
    assert action.urgent and action.screen == "Cash projection"


def test_top_up_later_and_above_zero_is_to_plan() -> None:
    action = top_up_action(
        "Cash account",
        500000,
        (date(2027, 3, 31), 420000),
        (date(2027, 3, 1), 30000),
        None,
        TODAY,
    )
    assert action is not None and action.amount_minor == 80000 and not action.urgent
    assert "below zero" not in action.reason


def test_no_action_when_the_account_stays_above_its_reserve() -> None:
    assert top_up_action("Cash", 500000, (TODAY, 600000), None, None, TODAY) is None


def test_a_due_date_already_passed_is_today_and_urgent() -> None:
    action = top_up_action("Cash", 500000, (TODAY, 450000), (date(2026, 12, 1), 50000), None, TODAY)
    assert action is not None and action.due == TODAY and action.urgent


def test_actions_are_urgent_first_then_by_date() -> None:
    later = Action("b", "B", "", "Goals", date(2027, 6, 1))
    soon = Action("c", "C", "", "Goals", date(2027, 2, 1))
    urgent = Action("a", "A", "", "Cash projection", date(2027, 3, 1), urgent=True)
    undated = Action("d", "D", "", "Goals")
    assert ordered([later, undated, soon, urgent]) == [urgent, soon, later, undated]
