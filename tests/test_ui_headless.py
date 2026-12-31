"""Drive the real screen code without a window: build every page and press its buttons.

A stand-in page records the dialogs the app opens, so the handlers attached to Save, Add, and
Delete buttons are called exactly as a click would call them.
"""

from datetime import date
from pathlib import Path
from typing import Any

import flet as ft
import pytest

from money_man.app import PAGES
from money_man.data.database import Database
from money_man.data.repository import Repository
from money_man.models.account import AccountSide
from money_man.models.month import Month
from money_man.ui.balance_page import account_dialog, update_balance_dialog
from money_man.ui.shell import AppContext


class FakePage:
    """Same dialog stack rules as ``ft.Page``: pop_dialog closes the topmost open dialog."""

    def __init__(self) -> None:
        self.dialogs: list[Any] = []

    def show_dialog(self, dialog: Any) -> None:
        dialog.open = True
        self.dialogs.append(dialog)

    def pop_dialog(self) -> None:
        top = next((d for d in reversed(self.dialogs) if d.open), None)
        if top is not None:
            top.open = False

    def update(self) -> None:
        pass

    @property
    def open_alerts(self) -> list[ft.AlertDialog]:
        return [d for d in self.dialogs if isinstance(d, ft.AlertDialog) and d.open]

    @property
    def open_alert(self) -> ft.AlertDialog:
        assert self.open_alerts, "no dialog open"
        return self.open_alerts[-1]

    @property
    def last_message(self) -> str:
        bars = [d for d in self.dialogs if isinstance(d, ft.SnackBar)]
        return bars[-1].content.value if bars else ""


def walk(control: Any):
    yield control
    for name in ("content", "controls", "actions"):
        child = getattr(control, name, None)
        if isinstance(child, list):
            for item in child:
                yield from walk(item)
        elif child is not None and hasattr(child, "__dict__") and not isinstance(child, str):
            yield from walk(child)


def find(root: Any, kind: type, label: str) -> Any:
    for control in walk(root):
        if isinstance(control, kind) and (
            getattr(control, "label", None) == label or getattr(control, "content", None) == label
        ):
            return control
    raise AssertionError(f"{kind.__name__} {label!r} not found")


def press(button: Any) -> None:
    button.on_click(None)


def view(name: str) -> int:
    return [label for label, _, _ in PAGES].index(name)


@pytest.fixture
def app(tmp_path: Path):
    path = tmp_path / "money.sqlite3"
    with Database(path) as database:
        database.migrate()
        repo = Repository(database)
        cash = repo.create_account("Cash", AccountSide.ASSET, "cash", "Checking Accounts")
        fund = repo.create_account("Fund", AccountSide.ASSET, "investment", "Investments")
        repo.set_balance(date(2026, 10, 31), cash, 1000_00)
        repo.set_balance(date(2026, 10, 31), fund, 5000_00)
        repo.set_balance(date(2026, 11, 30), cash, 1500_00)
    page = FakePage()
    context = AppContext(page, path, PAGES)  # type: ignore[arg-type]
    context.layout()
    return context, page, {"cash": cash, "fund": fund}


def test_every_page_renders(app) -> None:
    context, _, _ = app
    for index in range(len(PAGES)):
        context.show(index)
        assert context.body.content is not None


def test_update_balance_dialog_saves(app) -> None:
    context, page, ids = app
    accounts = context.read(lambda r: r.list_accounts())

    update_balance_dialog(context, accounts, ids["cash"])
    dialog = page.open_alert
    find(dialog, ft.TextField, "Date").value = "2026-12-14"
    find(dialog, ft.TextField, "Balance (CHF)").value = "1'750.20"
    press(find(dialog, ft.FilledButton, "Save"))

    assert page.last_message == "Balance saved."
    assert context.state.snapshot == date(2026, 12, 14)
    rows = context.read(lambda r: r.entry_rows())
    latest = {r.account_name: (r.amount_minor, r.source) for r in rows if r.snapshot_date.day == 14}
    assert latest == {"Cash": (1750_20, "manual"), "Fund": (5000_00, "carried")}
    assert page.open_alerts == []  # the form closed, not just the snackbar
    assert context.read(lambda r: r.forecast_runs()) == []  # only a monthly update starts one


def test_monthly_update_form(app) -> None:
    from money_man.ui.monthly_update import monthly_update_dialog

    context, page, ids = app
    day = context.read(lambda r: r.month_snapshot_day(date.today()))
    monthly_update_dialog(context)
    fields = {c.data: c for c in walk(page.open_alert) if isinstance(c, ft.TextField) and c.data}
    assert set(fields) == {ids["cash"], ids["fund"]}
    assert fields[ids["cash"]].value == ""  # nothing computed for a bank account

    fields[ids["cash"]].value = "abc"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert "Cash: " in page.last_message and len(page.open_alerts) == 1

    fields[ids["cash"]].value = "1'800"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == f"1 balance(s) saved on {day}. 1 account(s) left as before."
    rows = context.read(lambda r: r.entry_rows())
    on_day = {r.account_name: (r.amount_minor, r.source) for r in rows if r.snapshot_date == day}
    assert on_day == {"Cash": (1800_00, "manual"), "Fund": (5000_00, "carried")}
    assert page.open_alerts == []
    runs = context.read(lambda r: r.forecast_runs())
    assert [r.snapshot_date for r in runs] == [day] and len(runs[0].months) == 24

    # Reopened: the entered balance is shown, "same as before" copies the previous value.
    monthly_update_dialog(context)
    fields = {c.data: c for c in walk(page.open_alert) if isinstance(c, ft.TextField) and c.data}
    assert fields[ids["cash"]].value == "1800.00"
    buttons = [c for c in walk(page.open_alert) if isinstance(c, ft.IconButton)]
    fields[ids["fund"]].update = lambda: None  # not attached to a real page
    press(buttons[1])
    assert fields[ids["fund"]].value == "5000.00"


def test_invalid_amount_keeps_the_dialog_open(app) -> None:
    context, page, ids = app
    accounts = context.read(lambda r: r.list_accounts())

    update_balance_dialog(context, accounts, ids["cash"])
    find(page.open_alert, ft.TextField, "Balance (CHF)").value = "abc"
    press(find(page.open_alert, ft.FilledButton, "Save"))

    assert "not an amount" in page.last_message
    assert len(page.open_alerts) == 1


def test_add_account_dialog(app) -> None:
    context, page, _ = app

    account_dialog(context, None)
    find(page.open_alert, ft.TextField, "Name").value = "Pillar 3a"
    find(page.open_alert, ft.TextField, "Balance-sheet group").value = "Retirement Accounts"
    find(page.open_alert, ft.Dropdown, "Type").value = "retirement"
    press(find(page.open_alert, ft.FilledButton, "Save"))

    names = [a.name for a in context.read(lambda r: r.list_accounts())]
    assert "Pillar 3a" in names
    assert page.open_alerts == []


def test_archive_refused_then_delete_confirmed(app) -> None:
    context, page, ids = app
    fund = context.read(lambda r: r.get_account(ids["fund"]))

    account_dialog(context, fund)
    press(find(page.open_alert, ft.TextButton, "Archive"))
    assert "still holds" in page.last_message
    assert page.open_alerts == []

    blank = context.change(lambda r: r.create_account("Blank", AccountSide.ASSET, "other", "Other"))
    account_dialog(context, context.read(lambda r: r.get_account(blank)))
    press(find(page.open_alert, ft.TextButton, "Delete"))
    assert page.open_alert.title.value == "Delete Blank?"
    press(find(page.open_alert, ft.FilledButton, "Delete"))
    assert page.open_alerts == []
    assert "Blank" not in [a.name for a in context.read(lambda r: r.list_accounts())]


def test_transfer_form_adds_a_transfer(app) -> None:
    context, page, ids = app
    context.show(view("Transfers"))
    body = context.body.content
    find(body, ft.TextField, "Date").value = "2026-11-15"
    find(body, ft.Dropdown, "From").value = ids["cash"]
    find(body, ft.Dropdown, "To").value = ids["fund"]
    find(body, ft.TextField, "Amount (CHF)").value = "500"
    press(find(body, ft.FilledButton, "Add"))

    transfers = context.read(lambda r: r.list_transfers())
    assert [(t.amount_minor, t.transfer_date) for t in transfers] == [(500_00, date(2026, 11, 15))]
    assert "recorded" in page.last_message


def test_refused_change_is_reported_not_raised(app) -> None:
    context, page, ids = app

    context.change(lambda r: r.archive_account(ids["cash"]))

    assert "still holds" in page.last_message


def test_navigation_event(app) -> None:
    context, _, _ = app
    rail = context.layout().controls[0]

    class Event:
        control = rail

    rail.selected_index = view("Flows")
    rail.on_change(Event())
    assert context.state.view == view("Flows")

    context.show(1)
    assert rail.selected_index == 1


def test_account_pdf_asks_which_credits_are_from_revolut(app, monkeypatch) -> None:
    from test_statement_import import UBS_ACCOUNT_PDF

    from money_man.data.statement_import import parse_ubs_account_pdf
    from money_man.ui import transactions_page

    context, page, _ = app
    context.read(lambda r: r.create_account("UBS current", AccountSide.ASSET, "cash", "Cash"))
    monkeypatch.setattr(
        transactions_page,
        "read_statement",
        lambda path, product, references: parse_ubs_account_pdf(UBS_ACCOUNT_PDF, path.name),
    )
    transactions_page.statement_dialog(context, Path("Transactions.pdf"))
    ticks = [c for c in walk(page.open_alert) if isinstance(c, ft.Checkbox)]
    assert [t.value for t in ticks] == [True, True]  # the Wise row is certain: not asked
    ticks[0].value = False
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message.startswith("2 new, 0 already there")


def test_statement_import_dialog_then_categorize(app, tmp_path: Path) -> None:
    from test_statement_import import SWISSCARD

    from money_man.ui.cash_flow_page import category_dialog
    from money_man.ui.transactions_page import statement_dialog, transfer_dialog

    context, page, ids = app
    card = context.read(
        lambda r: r.create_account("SC credit card", AccountSide.LIABILITY, "credit_card", "Cards")
    )
    path = tmp_path / "SC-Transactions.csv"
    path.write_text(SWISSCARD, encoding="utf-8")

    statement_dialog(context, path)
    assert find(page.open_alert, ft.Dropdown, "Into account").value == card  # guessed
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message.startswith("3 new, 0 already there")
    assert page.open_alerts == []

    category_dialog(context, None)
    find(page.open_alert, ft.TextField, "Name").value = "Eating out"
    press(find(page.open_alert, ft.FilledButton, "Save"))

    context.state.extra["month"] = "2026-02"
    context.show(view("Cash flow"))
    texts = [c.value for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "Card spending categories" in texts and "Eating out" in texts
    assert not any("Budget" in str(t) for t in texts)

    context.show(view("Transactions"))
    rows = context.read(lambda r: r.list_transactions())
    cafe = next(t for t in rows if t.description.startswith("CAFE"))
    pickers = [
        c
        for c in walk(context.body.content)
        if isinstance(c, ft.Dropdown) and c.label == "Category"
    ]
    assert len(pickers) == 2  # the card payment is ignored: no category to pick
    eating = context.read(lambda r: r.list_categories())[0].id
    picker = pickers[[t.id for t in rows if not t.excluded].index(cafe.id)]
    picker.value = eating

    class Event:
        control = picker

    picker.on_select(Event())
    assert page.last_message.startswith("Category saved")

    payment = next(t for t in rows if t.direction == "inflow")
    accounts = context.read(lambda r: r.list_accounts())
    transfer_dialog(context, payment, [a for a in accounts if a.active])
    find(page.open_alert, ft.Dropdown, "Money went from").value = ids["cash"]
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert context.read(lambda r: len(r.list_transfers())) == 1
    assert page.open_alerts == []


def test_investments_and_equity_screens(app, tmp_path: Path, monkeypatch) -> None:
    from decimal import Decimal

    from test_equity_analysis import export_text, sale_text

    from money_man.data.equity_sale_import import parse_sale_confirmation
    from money_man.services.investments import account_portfolios, equity_summary
    from money_man.ui import equity_page
    from money_man.ui.equity_page import export_dialog, fetch_price, withholding_dialog
    from money_man.ui.investments_page import position_dialog

    context, page, ids = app
    context.show(view("Investments"))
    context.show(view("Equity plan"))  # empty states render

    accounts = context.read(lambda r: r.list_accounts())
    position_dialog(context, None, accounts)
    form = page.open_alert
    find(form, ft.Dropdown, "Account").value = ids["fund"]
    find(form, ft.TextField, "Ticker").value = "wrld"
    find(form, ft.TextField, "Asset class").value = "Stocks"
    find(form, ft.TextField, "Units").value = "10"
    find(form, ft.TextField, "Target weight (%)").value = "60"
    press(find(form, ft.FilledButton, "Save"))
    assert page.last_message == "WRLD saved."

    [portfolio] = context.read(account_portfolios)
    assert portfolio.missing_prices  # no price until fetched
    from money_man.data.market_prices import Quote
    from money_man.ui.investments_page import fetch_prices_dialog

    def fake(symbol: str):
        quotes = {"WRLD": Quote("WRLD", "Sample World ETF", "USD", Decimal(600), date.today())}
        quotes["USDCHF=X"] = Quote("USDCHF=X", "USD/CHF", "CHF", Decimal("0.9"), date.today())
        return quotes.get(symbol)

    fetch_prices_dialog(context, fake, lambda symbol: None)
    preview = next(c for c in walk(page.open_alert) if isinstance(c, ft.Text) and c.selectable)
    assert "Sample World ETF" in str(preview.value) and "540.0000" in str(preview.value)
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message.startswith("1 price(s) saved.")
    context.state.extra["investments_tab"] = ids["fund"]  # the account's tab
    context.show(view("Investments"))
    texts = [str(c.content) for c in walk(context.body.content) if isinstance(c, ft.OutlinedButton)]
    assert "Update prices" not in texts
    sync = next(
        c
        for c in walk(context.body.content)
        if isinstance(c, ft.TextButton) and str(c.content).startswith("Set the balance")
    )
    press(sync)
    [portfolio] = context.read(account_portfolios)
    assert portfolio.reconciled and portfolio.balance_minor == 5400_00
    texts = [c.value for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "600.00 USD" in texts  # the quoted price, with its currency

    from money_man.ui.investments_page import buy_dialog, sell_dialog

    [position] = portfolio.positions
    buy_dialog(context, position)
    notes = [str(c.value) for c in walk(page.open_alert) if isinstance(c, ft.Text)]
    assert any("600.00 USD = CHF 540.00 per unit" in n for n in notes)
    find(page.open_alert, ft.TextField, "Units bought").value = "2"
    find(page.open_alert, ft.TextField, "Cost (CHF, fees included)").value = "1'090.50"
    find(page.open_alert, ft.Dropdown, "Paid from").value = ids["cash"]
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message.startswith("Bought 2 WRLD for")
    [position] = context.read(account_portfolios)[0].positions
    assert (position.quantity, position.cost_basis_minor) == (12, 1090_50)
    [move] = context.read(lambda r: r.list_transfers())
    assert (move.from_account_id, move.to_account_id, move.amount_minor) == (
        ids["cash"],
        ids["fund"],
        1090_50,
    )
    sell_dialog(context, position)
    find(page.open_alert, ft.TextField, "Proceeds (CHF, after fees)").value = "3'300"
    find(page.open_alert, ft.TextField, "Units sold").value = "20"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert "Only 12 WRLD held" in page.last_message and len(page.open_alerts) == 1
    find(page.open_alert, ft.TextField, "Units sold").value = "6"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message.startswith("Sold 6 WRLD for CHF 3'300.00 on ")
    assert "realized +CHF 2'754.75" in page.last_message
    [position] = context.read(account_portfolios)[0].positions
    assert (position.quantity, position.cost_basis_minor) == (6, 545_25)

    # Charts: no history yet, then a fake Yahoo history of three month-ends.
    import flet_charts as fc

    from money_man.data.market_prices import History
    from money_man.ui.portfolio_charts import fetch_history

    context.show(view("Investments"))
    texts = [str(c.value) for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "Quarterly change in value" in texts and "No price history yet." in texts
    assert "Money in and out versus value change" in texts and "Trades" in texts
    assert "money out" in texts and "money in" in texts
    closes = tuple((date(2026, m, 27), Decimal(500 + 10 * m)) for m in (8, 9, 10))
    fake_history = {
        "WRLD": History("WRLD", "USD", closes),
        "USDCHF=X": History("USDCHF=X", "CHF", tuple((d, Decimal(1)) for d, _ in closes)),
    }
    [portfolio] = context.read(account_portfolios)
    fetch_history(context, portfolio, fake_history.get)
    assert page.last_message == "3 month-end prices added."
    context.show(view("Investments"))
    charts = [c for c in walk(context.body.content) if isinstance(c, fc.LineChart)]
    assert len(charts) == 1  # today's units at past prices
    assert any(isinstance(c, fc.BarChart) for c in walk(context.body.content))  # quarterly
    texts = [str(c.value) for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert any(t.startswith("From CHF 3'480.00 (Aug 2026)") for t in texts)

    shares = context.read(
        lambda r: r.create_account("Employer shares", AccountSide.ASSET, "employee_equity", "X")
    )
    path = tmp_path / "PortfolioDetails.csv"
    path.write_text(export_text(), encoding="utf-8")
    export_dialog(context, path)
    assert find(page.open_alert, ft.Dropdown, "Purchased shares are in").value == shares
    box = next(c for c in walk(page.open_alert) if isinstance(c, ft.Checkbox))
    assert (
        box.value
        and "20 shares at CHF 30.00 (Yahoo unreachable: portal price) = CHF 600.00"
        in str(box.label)
    )
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message.startswith("Plan imported: 3 purchases, 6 awards")
    held = context.read(
        lambda r: [e.amount_minor for e in r.entry_rows() if e.account_id == shares]
    )
    assert held == [600_00]

    summary = context.read(lambda r: equity_summary(r, date(2026, 12, 14)))
    withholding_dialog(context, summary)
    find(page.open_alert, ft.TextField, "Withholding at vesting (%)").value = "30"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    fetch_price(context, lambda symbol: None)
    assert page.last_message.startswith("No price from Yahoo")
    fetch_price(
        context,
        lambda symbol: Quote(symbol, "UBS GROUP N", "CHF", Decimal("31.5"), date.today()),
    )
    assert page.last_message.startswith("UBS share price CHF 31.50")
    summary = context.read(lambda r: equity_summary(r))
    assert summary.withholding == Decimal("0.3") and summary.price == Decimal("31.5")
    context.show(view("Equity plan"))
    texts = [c.value for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "2023" in texts and "2025" in texts and page.open_alerts == []
    assert any("No sale recorded" in str(t) for t in texts)
    sync = next(  # the balance sheet's CHF 600 against 20 shares at CHF 31.50
        c
        for c in walk(context.body.content)
        if isinstance(c, ft.TextButton)
        and str(c.content) == f"Set the balance of {date.today()} to CHF 630.00"
    )
    press(sync)
    assert page.last_message.startswith("Employer shares updated on the balance sheet")
    held = context.read(
        lambda r: [e.amount_minor for e in r.entry_rows() if e.account_id == shares]
    )
    months = [s.snapshot_date.isoformat()[:7] for s in context.read(lambda r: r.list_snapshots())]
    assert held == [630_00] and len(months) == len(set(months))  # one snapshot a month

    def fake_pdf(path: Path):
        sale = parse_sale_confirmation(sale_text())
        sale.source_file = "Equatex sale TEST0001"
        return sale

    monkeypatch.setattr(equity_page, "read_sale_confirmation", fake_pdf)
    equity_page.sales_dialog(context, [tmp_path / "confirmation.pdf"])
    preview = [c.value for c in walk(page.open_alert) if isinstance(c, ft.Text)]
    assert any("2023       delivery" in str(t) for t in preview)
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "1 sale(s) imported."
    equity_page.sales_dialog(context, [tmp_path / "confirmation.pdf"])
    preview = [c.value for c in walk(page.open_alert) if isinstance(c, ft.Text)]
    assert any("already imported" in str(t) for t in preview)
    context.close(page.open_alert)
    context.show(view("Equity plan"))
    texts = [str(c.value) for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "2026-08-10" in texts
    assert any(t.startswith("Plan year 2023: 27 released shares") for t in texts)

    # UBS risk: the stress cases first; the history-based tables once a history is fetched.
    from money_man.services.employer_risk import employer_risk
    from money_man.ui.employer_risk_view import assumptions_dialog, fetch_history

    assert "UBS risk" in texts and "Stress cases" in texts
    assert "How likely a loss is" not in texts
    fetch_history(context, lambda symbol, column: None)
    assert page.last_message.startswith("No history from Yahoo for UBSG.SW")

    def fake_monthly(symbol: str, column: str):
        keys = [f"{2000 + i // 12}-{i % 12 + 1:02d}" for i in range(240)]
        level = {"UBSG.SW": 1.0, "^990100-USD-STRD": 1.004, "CHF=X": 1.0, "URTH": 1.006}
        swing = 0.85 if symbol == "UBSG.SW" else 1.0
        return [
            (k, Decimal(repr(level[symbol] ** i * (swing if i % 7 == 3 else 1))))
            for i, k in enumerate(keys)
        ]

    fetch_history(context, fake_monthly)
    assert page.last_message == "Price history saved: 5 series, 1200 months."
    context.show(view("Equity plan"))
    texts = [str(c.value) for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "How likely a loss is" in texts and "Switching to MSCI World, 12 months later" in texts
    assert "Within 3 years" in texts
    risk = context.read(employer_risk)
    assert risk is not None and risk.dividend == pytest.approx(0.002 * 12, abs=0.001)
    assumptions_dialog(context, risk)
    find(page.open_alert, ft.TextField, "Months without a job").value = "12"
    find(page.open_alert, ft.TextField, "Cost of buying the ETF (%)").value = "0.3"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "Assumptions saved."
    risk = context.read(employer_risk)
    assert risk is not None and risk.job.months == 12 and risk.buy_cost == pytest.approx(0.003)


def test_overview_structure_charts(app) -> None:
    import flet_charts as fc

    context, _, _ = app
    context.show(view("Overview"))
    controls = list(walk(context.body.content))
    texts = [str(c.value) for c in controls if isinstance(c, ft.Text)]
    for title in (
        "Quarterly change in net worth",
        "Key ratios",
        "What you own and what you owe on 2026-11-30",
        "How soon could you use it?",
        "What your assets are invested in",
    ):
        assert title in texts
    assert "Debt to assets" in texts and "Available now" in texts
    assert "Where the change in net worth came from, per year" not in texts
    # quarterly change, and the waterfall of what is owned and owed
    assert sum(isinstance(c, fc.BarChart) for c in controls) == 2
    assert "Net worth" in texts and "100.0 %" in texts
    assert "Composition over time" not in texts
    # Every waterfall bar carries its amount in a tooltip, so colour is never the only key.
    waterfall = [c for c in controls if isinstance(c, fc.BarChart)][-1]
    tips = [str(rod.tooltip.text) for g in waterfall.groups for rod in g.rods if rod.tooltip]
    assert len(tips) == len(waterfall.groups) and any("CHF 1'500.00" in t for t in tips)
    # The tables: the ladder adds up, the allocation's bars have their own lengths.
    assert "Usable by then" in texts and "Net worth" in texts
    bars = [
        c.content.width
        for c in controls
        if isinstance(c, ft.Container)
        and c.alignment == ft.Alignment.CENTER_LEFT
        and isinstance(c.content, ft.Container)
        and c.content.height == 12
    ]
    assert len(bars) >= 2 and len(set(bars)) > 1 and max(bars) == 240


def test_real_estate_screen(app) -> None:
    from decimal import Decimal

    import flet_charts as fc

    from money_man.engine.loan import status
    from money_man.ui.real_estate_page import holding_dialog, loan_dialog, rate_dialog

    context, page, _ = app
    context.show(view("Real estate"))  # empty state
    asset = context.read(
        lambda r: r.create_account("Fund shares", AccountSide.ASSET, "real_estate", "X")
    )
    debt = context.read(
        lambda r: r.create_account("Fund loan", AccountSide.LIABILITY, "mortgage", "X")
    )

    holding_dialog(context, None)
    form = page.open_alert
    find(form, ft.Dropdown, "Account").value = asset
    find(form, ft.TextField, "Name").value = "Fund"
    find(form, ft.TextField, "Units").value = "500"
    find(form, ft.TextField, "Unit value (withdrawal value)").value = "200"
    find(form, ft.TextField, "Haircut (%)").value = "5"
    find(form, ft.Dropdown, "Financed by").value = debt
    press(find(form, ft.FilledButton, "Save"))
    assert page.last_message == "Fund saved."

    [holding] = context.read(lambda r: r.real_estate_holdings())
    loan_dialog(context, holding, None)
    form = page.open_alert
    find(form, ft.TextField, "Loan amount").value = "100000"
    find(form, ft.TextField, "Annual rate (%)").value = "3"
    find(form, ft.TextField, "Term (months, deferral included)").value = "120"
    find(form, ft.TextField, "Deferral (months)").value = "6"
    find(form, ft.TextField, "First month").value = "2020-01-31"
    find(form, ft.TextField, "Monthly insurance").value = "10"
    press(find(form, ft.FilledButton, "Save"))
    assert page.last_message == "Loan saved."

    rate_dialog(context, "EUR", None)
    find(page.open_alert, ft.TextField, "CHF per 1 EUR").value = "0.95"
    press(find(page.open_alert, ft.FilledButton, "Save"))

    context.show(view("Real estate"))
    controls = list(walk(context.body.content))
    texts = [str(c.value) for c in controls if isinstance(c, ft.Text)]
    assert "CHF 90'250.00" in texts  # 500 x 200 x 0.95 EUR x 0.95
    assert sum(isinstance(c, fc.LineChart) for c in controls) == 1
    assert sum(isinstance(c, fc.BarChart) for c in controls) == 1
    sync = next(
        c
        for c in controls
        if isinstance(c, ft.TextButton) and str(c.content).startswith("Set the balances")
    )
    press(sync)
    [loan] = context.read(lambda r: r.loans())
    expected = status(loan.terms, date.today()).balance * Decimal("0.95")
    rows = {
        r.account_name: r.amount_minor
        for r in context.read(lambda r: r.entry_rows())
        if r.snapshot_date == date.today()
    }
    assert rows["Fund shares"] == 90_250_00
    assert abs(rows["Fund loan"] - expected * 100) <= 1
    context.show(view("Real estate"))
    texts = [str(c.value) for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "The balance sheet matches these values." in texts


def test_budget_cash_flow_statement(app, tmp_path: Path) -> None:
    from decimal import Decimal

    from test_cash_flow_statement import payslip_text

    from money_man.data.market_prices import History
    from money_man.data.payslip_import import parse_payslip
    from money_man.ui.cash_flow_view import payslips_dialog, scpi_dialog

    context, page, _ = app
    pdf = tmp_path / "slip.pdf"
    pdf.write_bytes(b"%PDF")
    payslips_dialog(context, [pdf], reader=lambda path: parse_payslip(payslip_text()))
    preview = next(c for c in walk(page.open_alert) if isinstance(c, ft.Text) and c.selectable)
    assert "3'316.00" in str(preview.value)
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "1 payslip(s) imported."
    payslips_dialog(context, [pdf], reader=lambda path: parse_payslip(payslip_text()))
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message.startswith("1 payslip(s) imported. Replaces the stored payslip of")

    rate = History("EURCHF=X", "CHF", ((date(2026, 6, 30), Decimal("0.9")),))
    scpi_dialog(context, fetch=lambda symbol: rate)
    find(page.open_alert, ft.TextField, "Date received").value = "2026-06-30"
    find(page.open_alert, ft.TextField, "Amount (EUR)").value = "1'000"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "SCPI income of EUR 1'000.00 on 2026-06-30: CHF 900.00 at 0.9000."
    scpi_dialog(context, fetch=lambda symbol: None)  # Yahoo down: a typed rate
    find(page.open_alert, ft.TextField, "Date received").value = "15.05.2026"
    find(page.open_alert, ft.TextField, "Amount (EUR)").value = "100"
    find(page.open_alert, ft.TextField, "EUR/CHF rate (blank: Yahoo, month close)").value = "0,95"
    assert any(
        isinstance(c, ft.Text) and c.value == "CHF 900.00" for c in walk(page.open_alert)
    )  # the latest distributions are listed
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message.endswith("CHF 95.00 at 0.9500.")

    context.state.extra["month"] = "2026-06"
    context.show(view("Cash flow"))
    texts = [str(c.value) for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "After-tax income, 2026 to date" in texts
    assert "Investment" in texts and "future freedom" in texts  # the role and its words
    assert "CHF 3'316.00" in texts  # net pay
    assert "CHF 900.00" in texts  # SCPI distribution at 0.90
    assert any(t.startswith("Missing: 1 payslip(s) for 6 month(s)") for t in texts)


def test_balance_sheet_screen(app) -> None:
    context, _, _ = app
    context.show(view("Balance sheet"))
    texts = [c.value for c in walk(context.body) if isinstance(c, ft.Text)]
    assert "Net worth on 2026-11-30" in texts
    assert "+CHF 500.00 since 2026-10-31" in texts
    # The fund was carried over; nothing is computed here.
    assert "1 of 2 accounts entered by hand updated since 2026-10-31" in texts
    assert texts.count("not updated") == 1
    menu = next(c for c in walk(context.body) if isinstance(c, ft.PopupMenuButton))
    labels = [item.content for item in menu.items if item.content]
    assert labels == [
        "Update a balance",
        "Add account",
        "Show archived accounts",
        "Delete this snapshot",
    ]


def test_money_man_web_opens_the_browser(monkeypatch) -> None:
    from money_man import app as app_module

    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(app_module.ft, "run", lambda target, **kw: calls.append(kw))
    app_module.run_web(["--port", "9000"])
    assert calls == [{"view": ft.AppView.WEB_BROWSER, "port": 9000, "host": "127.0.0.1"}]


def test_balance_sheet_marks_computed_accounts(app, monkeypatch) -> None:
    from money_man.services.monthly_update import Suggestion
    from money_man.ui import balance_page

    context, _, ids = app
    found = {ids["fund"]: Suggestion(6000_00, "2 positions at their prices")}
    monkeypatch.setattr(balance_page, "suggested_balances", lambda r: found)
    context.show(view("Balance sheet"))
    texts = [c.value for c in walk(context.body) if isinstance(c, ft.Text)]
    assert (
        "1 of 1 accounts entered by hand updated since 2026-10-31 · 1 computed by the app" in texts
    )
    assert "computed" in texts and "not updated" not in texts
    assert "now CHF 6'000.00: saved at the next Monthly update" in texts
    tips = [getattr(c, "tooltip", None) for c in walk(context.body)]
    assert "Computed by the app: 2 positions at their prices" in tips


def test_ubs_export_rule_and_purchase_dialogs(app, tmp_path: Path) -> None:
    from decimal import Decimal

    from test_ubs_positions import EXPORT

    from money_man.data.portfolio_store import CASH_ID
    from money_man.services.investments import account_portfolios
    from money_man.ui.investment_rules import invest_dialog, rule_dialog
    from money_man.ui.ubs_export_dialog import ubs_export_dialog

    context, page, ids = app
    path = tmp_path / "positions.csv"
    path.write_text(EXPORT, encoding="utf-8")
    ubs_export_dialog(context, [path], search=lambda isin: None)
    form = page.open_alert
    find(form, ft.Dropdown, "Account of portfolio 0005").value = ids["fund"]
    press(find(form, ft.FilledButton, "Save"))
    assert page.open_alerts  # refused: the preview was built for no account
    dropdown = find(form, ft.Dropdown, "Account of portfolio 0005")
    dropdown.on_select(None)  # choosing the account rebuilds the preview
    press(find(form, ft.FilledButton, "Save"))
    assert page.last_message.startswith("2 position(s) imported from 1 portfolio(s).")
    context.show(view("Investments"))

    [portfolio] = context.read(account_portfolios)
    rule_dialog(context, portfolio, "Fund")
    form = page.open_alert
    fields = [c for c in walk(form) if isinstance(c, ft.TextField)]
    fields[0].value, fields[1].value = "60", "40"
    press(find(form, ft.FilledButton, "Save"))
    assert page.last_message == "Allocation rule of Fund saved."

    [portfolio] = context.read(account_portfolios)
    invest_dialog(context, portfolio, "Fund")
    form = page.open_alert
    find(form, ft.TextField, "Amount (CHF)").value = "100"
    find(form, ft.TextField, "Date").value = "2026-12-17"
    press(find(form, ft.FilledButton, "Save"))
    assert "kept as cash" in page.last_message
    held = {p.instrument_id: p.quantity for p in context.read(account_portfolios)[0].positions}
    assert held[CASH_ID] == Decimal("1.97")
    context.show(view("Investments"))


def test_investments_tabs_follow_the_way_money_is_invested(app, tmp_path: Path) -> None:
    from decimal import Decimal

    from money_man.data.portfolio_store import BY_HAND
    from money_man.ui.investments_page import TAB_KEY

    context, page, ids = app
    fund = ids["fund"]

    def setup(r) -> None:
        r.save_position(fund, "AAA", Decimal(2), 100_00, "Stocks", Decimal("0.6"))
        r.save_position(fund, "BBB", Decimal(1), 50_00, "Stocks", Decimal("0.4"))

    context.change(setup)
    context.show(view("Investments"))
    tabs = next(c for c in walk(context.body) if isinstance(c, ft.Tabs))
    assert [t.label for t in tabs.content.tabs] == ["All accounts", "Fund"]

    tabs.selected_index = 1
    tabs.on_change(type("E", (), {"control": tabs, "data": "1"})())
    assert context.state.extra[TAB_KEY] == fund
    body = context.body
    find(body, ft.FilledButton, "Invest by the rule")  # a rule adding up to 100 %: by the rule
    assert not any(isinstance(c, ft.TextButton) and c.content == "Buy" for c in walk(body))

    context.change(lambda r: r.set_money_in_mode(fund, BY_HAND))
    find(context.body, ft.TextButton, "Buy")
    with pytest.raises(AssertionError):
        find(context.body, ft.FilledButton, "Invest by the rule")


def test_an_account_with_overdrawn_cash_is_shown(app) -> None:
    from decimal import Decimal

    from money_man.data.portfolio_store import CASH_ID
    from money_man.ui.investments_page import TAB_KEY

    context, _, ids = app
    fund = ids["fund"]

    def setup(r) -> None:
        r.upsert_instrument("AAA", "Fund A", "Fund", "CHF", Decimal("0.01"))
        r.set_price("AAA", date.today(), Decimal(100))
        r.save_position(fund, "AAA", Decimal(10), 900_00, "Stocks")
        r.save_position(fund, CASH_ID, Decimal(1), 1_00, "Cash")
        with r.connection:
            r.connection.execute(
                "UPDATE positions SET quantity = '-19.02', cost_basis_minor = -1902 "
                "WHERE instrument_id = ?",
                (CASH_ID,),
            )

    context.change(setup)
    context.state.extra[TAB_KEY] = fund
    context.show(view("Investments"))
    bars = [c for c in walk(context.body) if isinstance(c, ft.ProgressBar)]
    assert sorted(b.value for b in bars) == [0.0, 1.0]  # -2 % and 102 % of the account


def test_investments_by_fund_across_accounts(app) -> None:
    from decimal import Decimal

    from money_man.ui.fund_table import OPEN_KEY
    from money_man.ui.investments_page import BY_ACCOUNT, VIEW_KEY

    context, page, ids = app
    fund = ids["fund"]
    year = date.today().year

    def setup(r) -> None:
        pot = r.create_account("Pot", AccountSide.ASSET, "investment", "Bank")
        r.upsert_instrument("AAA", "Fund A", "Fund", "CHF", Decimal("0.01"))
        r.set_price("AAA", date(year - 1, 12, 30), Decimal(100))
        r.set_price("AAA", date.today(), Decimal(110))
        r.save_position(fund, "AAA", Decimal(2), 150_00, "Stocks")
        r.save_position(pot, "AAA", Decimal(1), 100_00, "Stocks")

    context.change(setup)
    context.show(view("Investments"))
    texts = [str(c.value) for c in walk(context.body) if isinstance(c, ft.Text)]
    assert "Fund A" in texts and "+10.0 %" in texts  # one line, its year-to-date change
    assert "CHF 330" in texts and "+CHF 80" in texts  # 3 units at 110; cost 250
    assert "Fund · Pot" not in texts  # two accounts: opened on a click
    assert f"({date.today():%d.%m})" in texts  # the day the line's price is from

    chevron = next(
        c
        for c in walk(context.body)
        if isinstance(c, ft.IconButton) and c.tooltip == "Show the accounts"
    )
    chevron.on_click(None)
    assert "AAA" in context.state.extra[OPEN_KEY]
    texts = [str(c.value) for c in walk(context.body) if isinstance(c, ft.Text)]
    assert any(t.startswith("Pot  ·  1 units") for t in texts)
    assert "67 % of it" in texts  # the fund's main account holds 2 of its 3 units

    switch = next(c for c in walk(context.body) if isinstance(c, ft.SegmentedButton))
    switch.selected = [BY_ACCOUNT]
    switch.on_change(type("E", (), {"control": switch})())
    assert context.state.extra[VIEW_KEY] == BY_ACCOUNT
    texts = [str(c.value) for c in walk(context.body) if isinstance(c, ft.Text)]
    assert "Valued by" in texts


def test_ongoing_costs_are_edited_once_for_every_account(app) -> None:
    from decimal import Decimal

    from money_man.ui.investments_page import position_dialog

    context, page, ids = app

    def setup(r) -> None:
        pot = r.create_account("Pot", AccountSide.ASSET, "investment", "Bank")
        r.upsert_instrument("AAA", "Fund A", "Fund", "CHF", Decimal("0.0025"))
        r.save_position(ids["fund"], "AAA", Decimal(2), 150_00, "Stocks")
        r.save_position(pot, "AAA", Decimal(1), 100_00, "Stocks")

    context.change(setup)
    accounts = context.read(lambda r: r.list_accounts())
    position = next(
        p for p in context.read(lambda r: r.list_positions(ids["fund"])) if p.instrument_id == "AAA"
    )
    position_dialog(context, position, accounts)
    field = find(page.open_alert, ft.TextField, "Ongoing costs (%)")
    assert field.value == "0.25" and "the 2 accounts holding it" in str(field.helper)
    field.value = "0,22"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    ratios = {
        p.expense_ratio
        for p in context.read(lambda r: r.list_positions())
        if p.instrument_id == "AAA"
    }
    assert ratios == {Decimal("0.0022")}  # both accounts

    position_dialog(context, position, accounts)
    find(page.open_alert, ft.TextField, "Ongoing costs (%)").value = "12"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert "between 0 % and 10 %" in page.last_message

    position_dialog(context, position, accounts)
    find(page.open_alert, ft.TextField, "Ongoing costs (%)").value = ""
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert context.read(lambda r: r.list_positions(ids["fund"]))[0].expense_ratio is None


def test_file_picker_says_what_went_wrong(app, monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace

    from money_man.ui import file_picker

    context, page, _ = app
    page.services = []
    picked: list = []

    class Picker:
        result: list | None = None
        error: Exception | None = None
        asked: dict = {}

        async def pick_files(self, **kwargs: object):
            Picker.asked = kwargs
            if Picker.error:
                raise Picker.error
            return Picker.result

    monkeypatch.setattr(file_picker.ft, "FilePicker", Picker)

    def run(then=picked.append) -> None:
        asyncio.run(file_picker.import_files(context, "Payslips", ["pdf"], then, True))

    def chosen(path=None, data=None, name="payslip.pdf"):
        return SimpleNamespace(path=path, bytes=data, name=name)

    Picker.result = [chosen("C:/x/payslip.pdf")]
    run()
    assert [p.name for p in picked[0]] == ["payslip.pdf"] and page.services == []
    assert Picker.asked["with_data"] is False  # the desktop app reads the file itself

    page.dialogs.clear()
    Picker.result = None  # cancelled: nothing to say
    run()
    assert page.last_message == ""

    Picker.result = [chosen()]  # no path and no content
    run()
    assert page.last_message == file_picker.NO_CONTENT

    def broken(paths) -> None:
        raise KeyError("month")

    Picker.result = [chosen("C:/x/payslip.pdf")]
    run(broken)
    assert page.last_message.startswith("Could not open payslip.pdf:")

    Picker.error = RuntimeError("no dialog")
    run()
    assert page.last_message == "The file picker failed: no dialog"
    Picker.error = None


def test_browser_imports_from_a_temporary_copy(app, monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace

    from money_man.ui import file_picker

    context, page, _ = app
    page.services = []
    page.web = True

    class Picker:
        async def pick_files(self, **kwargs: object):
            assert kwargs["with_data"] is True  # the browser sends the content
            return [SimpleNamespace(path=None, bytes=b"pdf bytes", name="../payslip (17).pdf")]

    monkeypatch.setattr(file_picker.ft, "FilePicker", Picker)
    seen: list = []

    def preview(paths) -> None:
        seen.extend(paths)
        assert paths[0].read_bytes() == b"pdf bytes"
        context.form("Import payslips", [], lambda: True)

    asyncio.run(file_picker.import_files(context, "Payslips", ["pdf"], preview, True))
    copy = seen[0]
    assert copy.name == "payslip (17).pdf"  # its own name, no folder from the browser
    assert copy.parent.name.startswith(file_picker.TEMP_PREFIX) and copy.exists()

    # The preview reopens on the same file (a statement's product changed): still there.
    form = page.open_alert
    context.reopen(form, lambda: context.form("Import payslips", [], lambda: True))
    assert copy.exists()
    context.close(page.open_alert)  # cancelled or saved: the copy goes
    assert not copy.parent.exists()

    # A preview that fails also leaves nothing behind.
    def broken(paths) -> None:
        seen.append(paths[0])
        raise ValueError("not a payslip")

    asyncio.run(file_picker.import_files(context, "Payslips", ["pdf"], broken, True))
    assert not seen[-1].parent.exists()
    assert page.last_message.startswith("Could not open payslip (17).pdf")


def test_leftover_import_copies_are_removed(tmp_path) -> None:
    import os

    from money_man.ui.file_picker import STALE_SECONDS, TEMP_PREFIX, remove_leftovers

    old = tmp_path / f"{TEMP_PREFIX}old"
    new = tmp_path / f"{TEMP_PREFIX}new"
    other = tmp_path / "keep_me"
    for folder in (old, new, other):
        folder.mkdir()
    now = old.stat().st_mtime + STALE_SECONDS + 10
    os.utime(new, (now, now))
    os.utime(other, (0, 0))
    assert remove_leftovers(tmp_path, now) == 1
    assert not old.exists() and new.exists() and other.exists()


def test_ubs_transactions_check_the_year(app, tmp_path: Path) -> None:
    from test_ubs_transactions import EXPORT

    from money_man.checklist import month_checklist
    from money_man.ui.ubs_transactions_dialog import ubs_transactions_dialog

    context, page, ids = app
    context.change(lambda r: r.set_balance(date(2025, 12, 19), ids["fund"], 1000_00))
    context.change(lambda r: r.set_balance(date(2026, 12, 18), ids["fund"], 1200_00))
    path = tmp_path / "transactions.csv"
    path.write_text(EXPORT, encoding="utf-8")
    ubs_transactions_dialog(context, [path])
    form = page.open_alert
    texts = [c.value for c in walk(form) if isinstance(c, ft.Text)]
    assert any("Money in       CHF 195.00" in (t or "") for t in texts)
    press(find(form, ft.FilledButton, "Save"))
    assert page.open_alerts  # refused: no account chosen
    dropdown = find(form, ft.Dropdown, "Account of portfolio 0001")
    dropdown.value = ids["fund"]
    dropdown.on_select(None)  # rebuilds the preview: the trades against the app's
    texts = [c.value for c in walk(form) if isinstance(c, ft.Text)]
    assert any("Not recorded in the app, per day (" in (t or "") for t in texts)
    assert any("a fund the app does not have" in (t or "") for t in texts)
    press(find(form, ft.FilledButton, "Save"))
    assert page.last_message.startswith("5 transaction(s) imported from 1 portfolio(s):")

    context.show(view("Overview"))
    texts = [c.value for c in walk(context.body) if isinstance(c, ft.Text)]
    assert "Checked account by account" in texts
    assert "checked: 1 of 1 accounts, market +CHF 25.00" in texts
    assert any("(checked)" in (t or "") for t in texts)  # every account checked
    switch = next(c for c in walk(context.body) if isinstance(c, ft.Switch))
    switch.value = True
    switch.on_change(type("E", (), {"control": switch})())
    assert page.last_message == "Counted as a loss, apart from the market."
    texts = [c.value for c in walk(context.body) if isinstance(c, ft.Text)]
    assert "checked: 1 of 1 accounts, market CHF 0.00, loss +CHF 25.00" in texts
    steps = context.read(lambda r: month_checklist(r, Month(2026, 12), date(2026, 12, 18)))
    [step] = [s for s in steps if s.key == "ubs_transactions"]
    assert step.status == "done"


def test_fixed_cost_dialogs_read_the_months_typed(app) -> None:
    from money_man.ui.fixed_costs_view import add_dialog, end_dialog

    context, page, _ = app
    add_dialog(context, Month(2026, 12))
    form = page.open_alert
    assert find(form, ft.TextField, "First month paid (YYYY-MM)").value == "2026-12"
    find(form, ft.TextField, "Name (e.g. Rent, Basic health insurance)").value = "Rent"
    find(form, ft.TextField, "Amount each time (CHF)").value = "2000"
    find(form, ft.TextField, "Last month (YYYY-MM, blank: still running)").value = "2026-13"
    press(find(form, ft.FilledButton, "Save"))
    assert "'2026-13' is not a month" in page.last_message and page.open_alerts
    find(form, ft.TextField, "Last month (YYYY-MM, blank: still running)").value = ""
    press(find(form, ft.FilledButton, "Save"))
    assert page.last_message == "Rent added."
    [rent] = context.read(lambda r: r.fixed_costs())
    assert rent.start_month == Month(2026, 12) and rent.end_month is None

    end_dialog(context, rent, Month(2027, 3))
    form = page.open_alert
    field = find(form, ft.TextField, "Last month paid (YYYY-MM)")
    assert field.value == "2027-03"
    field.value = " 2027-06 "
    press(find(form, ft.FilledButton, "Save"))
    assert page.last_message == "Rent ends after 2027-06."
    assert context.read(lambda r: r.fixed_costs())[0].end_month == Month(2027, 6)


def test_trades_are_listed_per_day(app) -> None:
    from decimal import Decimal

    from money_man.ui.portfolio_charts import trades_section

    context, page, ids = app
    fund = ids["fund"]

    def buy(r) -> None:
        r.save_position(fund, "LU0000000001", Decimal("10"), 1000_00, "Stocks", name="Fund 01")
        r.save_position(fund, "LU0000000002", Decimal("10"), 1000_00, "Stocks", name="Fund 02")
        held = {p.instrument_id: p.id for p in r.list_positions(fund)}
        r.buy_units(held["LU0000000001"], Decimal("1"), 100_00, date(2026, 5, 11))
        r.buy_units(held["LU0000000002"], Decimal("1"), 50_00, date(2026, 5, 11))
        r.buy_units(held["LU0000000002"], Decimal("1"), 20_00, date(2026, 6, 2))

    context.change(buy)
    controls = trades_section(context, context.read(lambda r: r.list_trades(fund)))
    texts = [c.value for root in controls for c in walk(root) if isinstance(c, ft.Text)]
    assert texts.count("2026-05-11") == 1 + 2  # the day's line and its two trades
    assert "2 trades" in texts and "1 trade" in texts
    folds = [c for c in controls if isinstance(c, ft.Column)]
    assert folds and not any(f.visible for f in folds)
    heads = [c for c in controls if isinstance(c, ft.Container) and c.on_click]
    heads[1].on_click(None)  # the latest day first: 11 May is the second
    assert folds[1].visible


def test_pillar3a_check_dialog_saves(app, tmp_path: Path, monkeypatch) -> None:
    from decimal import Decimal

    from test_pillar3a import FUND_A, RECEIVING

    from money_man.data.pillar3a_import import parse_pillar3a_list
    from money_man.ui import pillar3a_dialog as dialog

    context, page, ids = app
    context.change(lambda r: r.upsert_instrument("A", FUND_A, "Fund", "CHF"))
    context.change(
        lambda r: r.save_position(ids["fund"], "A", Decimal("10"), 1000_00, "Stocks", Decimal(1))
    )
    monkeypatch.setattr(dialog, "read_pillar3a_list", lambda _: parse_pillar3a_list(RECEIVING))
    dialog.pillar3a_dialog(context, [tmp_path / "list.pdf"])
    form = page.open_alert
    texts = [c.value for c in walk(form) if isinstance(c, ft.Text)]
    assert any("UBS 3a ending 1111" in (t or "") for t in texts)
    field = find(form, ft.TextField, "1111: Example - Growth Fund Q")
    assert field.value == "10.000"  # the first check: the app's units
    press(find(form, ft.FilledButton, "Save"))
    assert page.last_message.startswith("Pillar 3a checked on 20.12.2027")
    assert context.read(lambda r: r.sub_account_ids()) == [ids["fund"]]


def test_browser_import_lists_its_folder(app, tmp_path: Path, monkeypatch) -> None:
    import asyncio
    import os

    from money_man.ui import file_picker

    context, page, _ = app
    page.web = True  # type: ignore[attr-defined]
    folder = tmp_path / "payslips"
    (folder / "2026").mkdir(parents=True)
    old, new = folder / "payslip 2026-01.pdf", folder / "2026" / "payslip 2026-02.pdf"
    for path in (old, new, folder / "notes.txt", folder / "~$lock.pdf"):
        path.write_text("x", encoding="utf-8")
    os.utime(old, (1_700_000_000, 1_700_000_000))
    monkeypatch.setattr(file_picker, "import_subfolder", lambda _: folder)
    assert file_picker.folder_files(folder, ["pdf"]) == [new, old]  # newest first, PDFs only
    opened: list[list[Path]] = []
    asyncio.run(file_picker.import_files(context, "Payslips", ["pdf"], opened.append, True, "x"))
    form = page.open_alert
    boxes = [c for c in walk(form) if isinstance(c, ft.Checkbox)]
    assert [b.label.split("   ")[0] for b in boxes] == [
        str(Path("2026") / "payslip 2026-02.pdf"),
        "payslip 2026-01.pdf",
    ]
    press(find(form, ft.FilledButton, "Import"))
    assert page.last_message.startswith("Tick a file first")  # nothing ticked
    boxes[1].value = True
    press(find(form, ft.FilledButton, "Import"))
    assert opened == [[old]] and not form.open  # the file itself: no copy


def test_checklist_import_step_opens_its_import(app) -> None:
    from money_man.checklist import DONE, TODO, Step
    from money_man.ui import checklist_page

    context, page, _ = app
    started: list[Any] = []
    page.run_task = lambda task, *args: started.append(task)  # type: ignore[attr-defined]
    todo = checklist_page._row(
        context, "2026-12", 1, Step("card", "Import the card statement", TODO, "", "Transactions")
    )
    press(find(todo, ft.FilledTonalButton, "Import..."))
    assert started == [checklist_page.pick_statement]
    find(todo, ft.TextButton, "Open Transactions")  # the screen stays one click away
    done = checklist_page._row(
        context, "2026-12", 1, Step("card", "Import the card statement", DONE, "", "Transactions")
    )
    assert not [c for c in walk(done) if isinstance(c, ft.FilledTonalButton)]
    assert set(checklist_page.IMPORTS) == {
        "equity",
        "ubs_export",
        "pillar3a",
        "ubs_transactions",
        "payslip",
        "card",
        "revolut",
    }


def test_one_theme_for_the_whole_app() -> None:
    from money_man.ui import theme

    assert theme.app_theme().color_scheme.primary == theme.PUMPKIN  # type: ignore[union-attr]
    assert theme.change_color(1) == theme.RISE and theme.change_color(-1) == theme.FALL
    assert theme.change_color(0) == theme.TEXT_PRIMARY


def test_finance_screen_and_overview_banner_show_the_action(app, monkeypatch) -> None:
    from datetime import date

    from money_man.engine.actions import Action
    from money_man.ui import finance_page

    context, page, _ = app
    action = Action(
        "top-up",
        "Top up Cash: CHF 100.00 before 23.12.2026",
        "It falls below its reserve.",
        "Cash projection",
        date(2026, 12, 23),
        10000,
        urgent=True,
    )
    monkeypatch.setattr(finance_page, "open_actions", lambda r, **_: [action])
    controls = finance_page.finance_page(context)
    card = next(
        c
        for c in controls
        if any(isinstance(t, ft.Text) and t.value == action.title for t in walk(c))
    )
    press(find(card, ft.OutlinedButton, "Open Cash projection"))
    assert context.state.view == view("Cash projection")
    banner = finance_page.actions_banner(context)
    assert banner and any(
        isinstance(t, ft.Text) and t.value == action.title for t in walk(banner[0])
    )
    press(find(banner[0], ft.TextButton, "See Finance (1 action)"))
    assert context.state.view == view("Finance")
    monkeypatch.setattr(finance_page, "open_actions", lambda r, **_: [])
    assert finance_page.actions_banner(context) == []
    assert any(
        isinstance(c, ft.Text) and str(c.value).startswith("Every rule is met")
        for c in finance_page.finance_page(context)
    )


def test_finance_screen_shows_financial_freedom_once_the_birth_date_is_set(app) -> None:
    from money_man.services.freedom import FreedomSettings, save_settings
    from money_man.ui import finance_page

    context, _, ids = app
    context.state.extra[finance_page.TAB_KEY] = "Freedom"

    def texts() -> list[str]:
        return [
            str(t.value)
            for c in finance_page.finance_page(context)
            for t in walk(c)
            if isinstance(t, ft.Text)
        ]

    assert any(t.startswith("Enter your birth date") for t in texts())
    context.read(lambda r: r.update_account(ids["fund"], "Fund", "investment", "Family Accounts"))
    context.read(lambda r: save_settings(r, FreedomSettings(birth_date=date(1990, 3, 15))))
    shown = texts()
    assert "Counted accounts today" in shown and "Needed today (Baseline)" in shown
    assert any(t.startswith("Target: 31.12.") for t in shown)

    # The stress test is folded and computed only once opened.
    assert "Stress test" in shown and "Salary growth" not in shown
    controls = finance_page.finance_page(context)
    head = next(
        c
        for top in controls
        for c in walk(top)
        if isinstance(c, ft.Container)
        and c.on_click
        and any(isinstance(t, ft.Text) and t.value == "Stress test" for t in walk(c))
    )
    head.on_click(None)  # type: ignore[misc, call-arg]
    inside = [c for top in controls for c in walk(top)]
    assert "Salary growth" in [t.value for t in inside if isinstance(t, ft.Text)]
    rate = next(
        c for c in inside if isinstance(c, ft.TextField) and c.label == "Withdrawal rate, %"
    )
    before = context.read(lambda r: r.get_setting("freedom.settings"))
    rate.value = "3"
    rate.on_submit(None)  # type: ignore[misc, call-arg]
    assert context.read(lambda r: r.get_setting("freedom.settings")) == before  # only a trial


def test_finance_screen_shows_the_budget_and_saves_a_typed_amount(app, monkeypatch) -> None:
    from money_man.data.statement_import import OUTFLOW, Statement, StatementRow
    from money_man.services import budget
    from money_man.ui import budget_view as screen

    context, page, _ = app
    card = context.read(
        lambda r: r.create_account("Budget card", AccountSide.LIABILITY, "credit_card", "Cards")
    )
    context.read(lambda r: r.create_category("Travel", "expense"))

    def spend(name: str, day: date, amount: int) -> None:
        row = StatementRow(day, amount, OUTFLOW, "SHOP")
        context.read(lambda r: r.commit_statement(card, Statement(name, "ubs_card", [row])))

    def show(today: date) -> list[str]:
        monkeypatch.setattr(
            screen, "budget_view", lambda r, year: budget.budget_view(r, today, year)
        )
        monkeypatch.setattr(screen, "budget_years", lambda r: budget.budget_years(r, today))
        return [
            str(t.value)
            for c in screen.budget_section(context)
            for t in walk(c)
            if isinstance(t, ft.Text)
        ]

    spend("a.csv", date(2026, 3, 2), 1000_00)
    plan = show(date(2026, 12, 20))
    assert "Budget 2027" in plan and "Origin" in plan and "Total spending" in plan
    press(find(screen.budget_section(context)[0], ft.OutlinedButton, "Edit amounts"))
    find(page.open_alert, ft.TextField, "Travel (now 0)").value = "1200"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "Budget 2027 saved."
    assert "typed" in show(date(2026, 12, 20))
    spend("b.csv", date(2027, 2, 2), 900_00)
    tracked = show(date(2027, 2, 10))
    assert "Spent to end January" in tracked and "Landing" in tracked
    # December 2027: 2028 is shown, 2027 can be chosen (the statements start before its base).
    spend("c.csv", date(2025, 11, 30), 10_00)
    assert "Budget 2028" in show(date(2027, 12, 5))
    find(screen.budget_section(context)[0], ft.Dropdown, "Year")
    context.state.extra[screen.YEAR_KEY] = 2027
    assert "Budget 2027" in show(date(2027, 12, 5))


def test_finance_screen_shows_the_returns_and_saves_the_pension_interest(app) -> None:
    from money_man.services.returns import pension_rates
    from money_man.ui import returns_view as screen

    context, page, _ = app

    def fill(r) -> None:
        account = r.create_account("Pillar 2 x", AccountSide.ASSET, "retirement", "Pension")
        r.set_balance(date(2030, 12, 20), account, 1000_00)
        r.set_balance(date(2031, 1, 20), account, 1000_00)
        r.set_balance(date(2031, 12, 20), account, 1100_00)
        r.set_balance(date(2032, 1, 20), account, 1150_00)

    context.read(fill)

    def show() -> list[str]:
        return [
            str(t.value)
            for c in screen.returns_section(context)
            for t in walk(c)
            if isinstance(t, ft.Text)
        ]

    context.state.extra[screen.YEAR_KEY] = 2031
    assert "World index, in CHF" in show() and "Pillar 2 x" in show()
    find(screen.returns_section(context)[0], ft.Dropdown, "Year")
    press(find(screen.returns_section(context)[0], ft.OutlinedButton, "Pension interest"))
    label = "Interest rate credited for 2031, in %"
    find(page.open_alert, ft.TextField, label).value = "2.5"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert context.read(pension_rates) == {2031: 0.025}
    assert "2.5 %" in show() and "interest rate typed" in show()


def test_unlisted_shares_can_be_ticked_as_euros(app) -> None:
    from money_man.models.account import AccountSide
    from money_man.services.risk import euro_accounts
    from money_man.ui import risk_view as screen

    context, page, _ = app
    day = date(2026, 12, 20)

    def add(r):
        shares = r.create_account("Unlisted shares", AccountSide.ASSET, "private_equity", "X")
        fund = r.create_account("Some fund", AccountSide.ASSET, "investment", "X")
        r.set_balance(day, shares, 1000_00)
        r.set_balance(day, fund, 1000_00)
        return shares

    shares = context.change(add)
    names = [name for _, name in context.read(screen._euro_candidates)]
    assert "Unlisted shares" in names and "Some fund" not in names
    press(find(screen.risk_section(context)[0], ft.OutlinedButton, "Settings"))
    dialog = page.open_alert
    (box,) = [
        c for c in walk(dialog) if isinstance(c, ft.Checkbox) and c.label == "Unlisted shares"
    ]
    box.value = True
    press(find(dialog, ft.FilledButton, "Save"))
    assert shares in context.read(euro_accounts)
    view = context.read(screen.risk_view)
    assert view is not None and 1000_00 in [x.amount_minor for x in view.euro]


def test_finance_screen_shows_the_risk_and_saves_a_limit(app) -> None:
    from money_man.services.risk import Limits, risk_limits
    from money_man.ui import risk_view as screen

    context, page, _ = app

    def show() -> list[str]:
        return [
            str(t.value)
            for c in screen.risk_section(context)
            for t in walk(c)
            if isinstance(t, ft.Text)
        ]

    assert "Cash covers" in show() and "If the salary stops" in show()
    press(find(screen.risk_section(context)[0], ft.OutlinedButton, "Settings"))
    label = "UBS shares, at most (% of net worth)"
    find(page.open_alert, ft.TextField, label).value = "12.5"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert context.read(risk_limits) == Limits(employer_share=0.125)
    assert "of net worth, limit 12.5 %" in show()


def test_finance_screen_shows_the_tax_and_saves_a_return(app) -> None:
    from money_man.services.tax import tax_return
    from money_man.ui import tax_view as screen

    context, page, _ = app

    def show() -> list[str]:
        return [
            str(t.value)
            for c in screen.tax_section(context)
            for t in walk(c)
            if isinstance(t, ft.Text)
        ]

    assert "Net to declare" in show() and "Tax on the next CHF 100" not in show()
    press(find(screen.tax_section(context)[0], ft.OutlinedButton, "Tax return"))
    for label, value in (
        ("Tax year", "2025"),
        ("Taxable income, canton (code 800)", "60'000"),
        ("Taxable income, federal (code 800)", "61'000"),
        ("Taxable wealth (code 800)", "0"),
        ("Total tax, all three", "10'000.50"),
        ("Commune's coefficient, %", "70"),
    ):
        find(page.open_alert, ft.TextField, label).value = value
    press(find(page.open_alert, ft.FilledButton, "Save"))
    last = context.read(tax_return)
    assert last is not None and last.tax_minor == 10_000_50 and last.commune == 0.70
    assert "Tax on the next CHF 100" in show()
    press(find(screen.tax_section(context)[0], ft.OutlinedButton, "Accounts"))
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert "No" in show() or "New since 2025" in show()


def test_finance_screen_has_a_tab_per_slice(app, monkeypatch) -> None:
    from money_man.engine.actions import Action
    from money_man.ui import finance_page

    context, _, _ = app

    def texts() -> list[str]:
        return [str(t.value) for t in walk(context.body) if isinstance(t, ft.Text)]

    context.show(view("Finance"))
    tabs = next(c for c in walk(context.body) if isinstance(c, ft.Tabs))
    names = [t.label for t in tabs.content.tabs]
    assert names == [
        "Summary",
        "Freedom",
        "Budget",
        "Returns",
        "Risk",
        "Tax",
        "Next franc",
        "Projects",
    ]
    for index, name in enumerate(names):  # every tab opens, and only its own section shows
        tabs.selected_index = index
        tabs.on_change(type("E", (), {"control": tabs, "data": str(index)})())
        assert context.state.extra[finance_page.TAB_KEY] == name
        assert ("Net to declare" in texts()) == (name == "Tax")
        assert ("If the salary stops" in texts()) == (name == "Risk")
        assert ("Uses of the same amount" in texts()) == (name == "Next franc")

    action = Action("tax-3a", "Pillar 3a", "Room left.", "Finance", tab="Tax")
    monkeypatch.setattr(finance_page, "open_actions", lambda r, **_: [action])
    press(find(finance_page.actions_banner(context)[0], ft.TextButton, "See Finance (1 action)"))
    assert context.state.extra[finance_page.TAB_KEY] == "Summary"
    press(find(context.body, ft.OutlinedButton, "Open Tax"))
    assert "Net to declare" in texts()

    context.state.extra[finance_page.TAB_KEY] = "Summary"  # a line of the summary opens its tab
    context.render()
    row = next(
        c for c in walk(context.body) if isinstance(c, ft.Container) and c.tooltip == "Open Risk"
    )
    press(row)
    assert "If the salary stops" in texts()


def test_next_franc_compares_a_typed_amount_and_saves_the_conditions(app) -> None:
    from decimal import Decimal

    from money_man.engine.loan import LoanTerms
    from money_man.engine.next_franc import LoanConditions
    from money_man.engine.real_estate import Holding, Loan
    from money_man.services.next_franc import loan_conditions
    from money_man.ui import finance_page

    context, page, _ = app
    context.state.extra[finance_page.TAB_KEY] = "Next franc"

    def setup(r) -> tuple[str, str]:
        flat = r.create_account("Flat", AccountSide.ASSET, "real_estate", "X")
        loan = r.create_account("Flat loan", AccountSide.LIABILITY, "loan", "X")
        terms = LoanTerms(Decimal(900_000), Decimal("0.02"), 360, 0, date(2026, 1, 1))
        r.save_loan(Loan(loan, "CHF", terms))
        zero, one = Decimal(0), Decimal(1)
        r.save_holding(Holding(flat, "Flat", one, one, "CHF", zero, loan_account_id=loan))
        return flat, loan

    _, loan = context.read(setup)
    context.show(view("Finance"))

    def texts() -> list[str]:
        return [str(t.value) for t in walk(context.body) if isinstance(t, ft.Text)]

    assert "short of repaying the loan" in texts() and "enter the conditions" in texts()
    press(find(context.body, ft.OutlinedButton, "Loan conditions"))
    dialog = page.dialogs[-1]
    fields = [c for c in walk(dialog) if isinstance(c, ft.TextField)]
    fields[0].value, fields[1].value = "7'000", "1,5 %"
    press(find(dialog, ft.FilledButton, "Save"))
    assert context.read(lambda r: loan_conditions(r, loan)) == LoanConditions(
        Decimal(7000), Decimal("0.015")
    )
    assert "above: 1.5 % at most" in texts()

    field = next(c for c in walk(context.body) if isinstance(c, ft.TextField))
    field.value = "8'000"
    press(find(context.body, ft.OutlinedButton, "Compare"))
    assert any(t.startswith("What CHF 8'000 is worth") for t in texts())
    assert any("penalty 120 at most" in t for t in texts())
    field = next(c for c in walk(context.body) if isinstance(c, ft.TextField))
    field.value = "abc"
    press(find(context.body, ft.OutlinedButton, "Compare"))
    assert any(t.startswith("What CHF 8'000 is worth") for t in texts())  # unchanged


def test_the_tax_return_form_refuses_letters() -> None:
    from money_man.ui.tax_view import _amount

    assert _amount(ft.TextField(value="1'234.50"), "Total tax") == 1234_50
    assert _amount(ft.TextField(value=""), "Total tax", required=False) is None
    for text in ("abc", "-5", "1.234"):
        with pytest.raises(ValueError, match="Total tax: enter an amount"):
            _amount(ft.TextField(value=text), "Total tax")


def test_revolut_import_and_trips(app, tmp_path: Path) -> None:
    from test_trips import CHF, EUR, KES, _files

    from money_man.ui import transactions_page

    context, page, _ = app
    context.read(lambda r: r.create_account("Revolut current", AccountSide.ASSET, "cash", "Cash"))
    context.read(lambda r: r.setup_default_categories())
    paths = _files(tmp_path, chf=CHF, eur=EUR, kes=KES)

    def texts() -> str:
        shown = [c for c in walk(page.open_alert) if isinstance(c, ft.Text)]
        return " ".join(str(c.value or "".join(s.text or "" for s in c.spans or [])) for c in shown)

    transactions_page.open_statements(context, paths)
    assert "3 files read as one account" in texts() and "Travel" not in texts()
    # The trips open over the import; closing them sorts its preview again.
    press(find(page.open_alert, ft.TextButton, "Trips"))
    find(page.open_alert, ft.TextField, "Trip").value = "Lakes"
    find(page.open_alert, ft.TextField, "From").value = "01.06.2026"
    find(page.open_alert, ft.TextField, "To").value = "14.06.2026"
    press(find(page.open_alert, ft.FilledButton, "Add trip"))
    assert "Lakes" in texts()
    press(find(page.open_alert, ft.TextButton, "Close"))
    assert "Travel: Lakes" in texts() and "of which cash CHF 60.60" in texts()
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "Revolut: 11 new, 0 already there, 3 on a trip."
    assert page.open_alerts == []

    # A booking paid before leaving, linked on its own line.
    context.state.extra["tx_month"] = "2026-05"
    context.show(view("Transactions"))
    rows = context.read(lambda r: r.list_transactions(month="2026-05"))
    trip = context.read(lambda r: r.list_trips())[0]
    fields = [
        c
        for c in walk(context.body.content)
        if isinstance(c, ft.Dropdown) and c.label == "Trip or project"
    ]
    spending = [t for t in rows if not t.excluded]
    field = fields[[t.description for t in spending].index("motorhire.com")]
    field.value = f"trip:{trip.id}"

    class Chosen:
        control = field

    field.on_select(Chosen())
    assert context.read(lambda r: r.trip_totals())[trip.id].total_minor == 169_60
