"""The Finance screen's summary lines, on made-up figures."""

from datetime import date

from money_man.services.returns import AccountReturn, ReturnsView
from money_man.ui.summary_view import freedom_line, returns_line, risk_line, tax_line


def account(name: str, rate: float | None, average: int, invested: bool) -> AccountReturn:
    return AccountReturn(name, name, "X", 0, rate, average, invested=invested)


def test_the_returns_line_shows_the_largest_investment_account() -> None:
    accounts = (
        account("Property", 0.03, 900_00, False),  # larger, but not next to a stock index
        account("Fund A", 0.08, 200_00, True),
        account("Fund B", 0.05, 500_00, True),
        account("Fund C", None, 800_00, True),  # its return is not known
    )
    view = ReturnsView(2026, date(2025, 12, 20), date(2026, 12, 20), accounts, 0.10, ())
    figure, detail, colour = returns_line(view)
    assert figure == "Fund B 5.0 %" and detail.startswith("world index 10.0 % in 2026")
    assert colour is None


def test_lines_without_data_say_what_is_missing() -> None:
    for line in (freedom_line(None), returns_line(None), risk_line(None), tax_line(None)):
        assert line[0] == "–" and line[1] and line[2] is None
