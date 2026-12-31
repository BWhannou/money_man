from dataclasses import replace
from datetime import date

import flet as ft
import flet_charts as fc
import pytest
from test_ui_headless import app, view, walk  # noqa: F401

from money_man.engine.balance_sheet import NetWorthPoint
from money_man.engine.year_on_year import (
    CHECKED,
    ESTIMATE,
    NOT_SPLIT,
    AccountCheck,
    YearCheck,
    average,
    split_of,
    window_months,
    year_on_year,
)
from money_man.models.month import Month
from money_man.ui.overview import LOSS, MARKET, NEW_MONEY, year_chart, year_section, year_tile


def point(day: date, net: int) -> NetWorthPoint:
    return NetWorthPoint(day, net, 0)


def monthly(start_year: int, values: list[int]) -> list[NetWorthPoint]:
    """One balance sheet on the 18th of each month from January ``start_year``."""
    return [point(date(start_year + i // 12, i % 12 + 1, 18), v) for i, v in enumerate(values)]


def test_each_sheet_is_compared_with_the_one_closest_to_a_year_before() -> None:
    history = [
        point(date(2025, 11, 19), 90_00),
        point(date(2025, 12, 19), 100_00),  # 364 days before 18.12.2026: the closest
        point(date(2026, 12, 18), 132_50),
    ]
    [change] = year_on_year(history)
    assert (change.start, change.end) == (date(2025, 12, 19), date(2026, 12, 18))
    assert change.relative == pytest.approx(0.325)
    assert change.new_money is None and change.market is None


def test_the_split_uses_the_months_between_the_two_sheets() -> None:
    year = [Month(2026, m) for m in range(1, 13)]
    assert window_months(date(2025, 12, 19), date(2026, 12, 18)) == year
    seen: list[list[Month]] = []

    def kept(months: list[Month]) -> int | None:
        seen.append(months)
        return 36_00

    [change] = year_on_year(
        [point(date(2025, 12, 19), 100_00), point(date(2026, 12, 18), 132_50)], kept
    )
    assert seen == [year]
    assert change.new_money == pytest.approx(0.36)
    assert change.market == pytest.approx(-0.035) and change.market_minor == -3_50


def test_the_average_needs_twelve_changes() -> None:
    history = monthly(2025, [100_00] * 12 + [110_00] * 11)
    assert len(year_on_year(history)) == 11 and average(year_on_year(history)) is None
    history = monthly(2025, [100_00] * 12 + [110_00] * 11 + [130_00])
    assert average(year_on_year(history)) == pytest.approx((11 * 0.1 + 0.3) / 12)


def texts(controls: list[ft.Control]) -> list[str]:
    return [str(c.value) for root in controls for c in walk(root) if isinstance(c, ft.Text)]


def test_the_tile_and_chart_say_what_is_known() -> None:
    history = monthly(2025, [100_00] * 12 + [110_00] * 12)
    unsplit = year_on_year(history)
    shown = texts([year_tile(unsplit)])
    assert "+10.0 %   +CHF 10.00" in shown
    assert "since 18.12.2025 · 12-month avg +10.0 %" in shown
    assert "split: needs a payslip for each month since 12.2025" in shown
    assert "Total, not split" in texts(year_section(unsplit))

    split = year_on_year(history, lambda months: 12_00)
    shown = texts([year_tile(split)])
    assert "new money +12.0 % · market -2.0 % (estimate)" in shown
    assert "Total, not split" not in texts(year_section(split))
    assert "12-month average +10.0 %" in texts(year_section(split))
    assert year_section([]) == [] and "not enough history" in texts([year_tile([])])


def test_the_overview_shows_the_year_on_year_change(app) -> None:  # noqa: F811
    context, _, _ = app
    context.show(view("Overview"))
    shown = [str(c.value) for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "Year on year" in shown and "Over 12 months" not in shown


def last_bar(chart: ft.Control) -> list[tuple[float, float, str]]:
    bars = next(c for c in walk(chart) if isinstance(c, fc.BarChart))
    [rod] = bars.groups[-1].rods
    return [(i.from_y, i.to_y, i.color) for i in rod.stack_items]


def test_the_tile_and_the_chart_show_the_same_split() -> None:
    """Whatever is known (nothing, the estimate, or every account checked with a loss), the
    tile and the chart's latest bar read one split."""
    history = monthly(2025, [100_00] * 12 + [110_00] * 12)
    unsplit = year_on_year(history)
    estimate = year_on_year(history, lambda months: 12_00)
    check = YearCheck(
        (
            AccountCheck("a", "Fund", 50_00, 56_00, 1_00),  # market +5
            AccountCheck("b", "Crowdfunding loan", 3_00, 0, 0, loss=True),  # loss -3
        )
    )
    checked = estimate[:-1] + [replace(estimate[-1], check=check)]
    assert [split_of(c[-1]).source for c in (unsplit, estimate, checked)] == [
        NOT_SPLIT,
        ESTIMATE,
        CHECKED,
    ]
    split = split_of(checked[-1])
    assert (split.new_money_minor, split.market_minor, split.loss_minor) == (8_00, 5_00, -3_00)
    assert split.new_money_minor + split.market_minor + split.loss_minor == 10_00

    assert "new money +8.0 % · market +5.0 % · loss -3.0 % (checked)" in texts([year_tile(checked)])
    assert last_bar(year_chart(checked)) == [
        (0.0, pytest.approx(0.08), NEW_MONEY),
        (pytest.approx(0.08), pytest.approx(0.13), MARKET),
        (pytest.approx(-0.03), 0.0, LOSS),
    ]
    assert "Loss" in texts(year_section(checked))
    # the estimate: the tile's figures are the lighter bar's
    assert "new money +12.0 % · market -2.0 % (estimate)" in texts([year_tile(estimate)])
    [(low, high, _), (m_low, m_high, _)] = last_bar(year_chart(estimate))
    assert (high - low, m_low, m_high) == (pytest.approx(0.12), pytest.approx(-0.02), 0.0)


def test_a_sale_booked_after_the_end_of_the_list_is_no_loss() -> None:
    from money_man.engine.year_on_year import AccountYear, check_year

    start, end = date(2025, 12, 19), date(2026, 12, 31)
    # Sold on the list's last day, booked four days later; also recorded in the app.
    account = AccountYear(
        "a",
        "Fund",
        "investment",
        {start: 10000_00, end: 7000_00},
        [(date(2026, 12, 22), -4000_00)],
        [(date(2025, 1, 1), date(2026, 12, 18))],
        trades=[(date(2026, 12, 18), -4000_00), (date(2026, 12, 23), 500_00)],
    )
    (found,) = check_year([account], start, end).accounts
    # 7'000 - 10'000 + 4'000 sold - 500 bought after the list: a gain of 500, once each.
    assert found.money_in_minor == -3500_00 and found.rest_minor == 500_00
