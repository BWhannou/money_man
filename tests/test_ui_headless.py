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
from money_man.ui.balance_page import account_dialog, update_balance_dialog
from money_man.ui.shell import AppContext


class FakePage:
    def __init__(self) -> None:
        self.dialogs: list[Any] = []

    def show_dialog(self, dialog: Any) -> None:
        self.dialogs.append(dialog)

    def pop_dialog(self) -> None:
        if self.dialogs:
            self.dialogs.pop()

    def update(self) -> None:
        pass

    @property
    def open_alert(self) -> ft.AlertDialog:
        alerts = [d for d in self.dialogs if isinstance(d, ft.AlertDialog)]
        assert alerts, "no dialog open"
        return alerts[-1]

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
    assert not any(isinstance(d, ft.AlertDialog) for d in page.dialogs)  # closed


def test_invalid_amount_keeps_the_dialog_open(app) -> None:
    context, page, ids = app
    accounts = context.read(lambda r: r.list_accounts())

    update_balance_dialog(context, accounts, ids["cash"])
    find(page.open_alert, ft.TextField, "Balance (CHF)").value = "abc"
    press(find(page.open_alert, ft.FilledButton, "Save"))

    assert "not an amount" in page.last_message
    assert page.open_alert is not None


def test_add_account_dialog(app) -> None:
    context, page, _ = app

    account_dialog(context, None)
    find(page.open_alert, ft.TextField, "Name").value = "Pillar 3a"
    find(page.open_alert, ft.TextField, "Balance-sheet group").value = "Retirement Accounts"
    find(page.open_alert, ft.Dropdown, "Type").value = "retirement"
    press(find(page.open_alert, ft.FilledButton, "Save"))

    names = [a.name for a in context.read(lambda r: r.list_accounts())]
    assert "Pillar 3a" in names


def test_transfer_form_adds_a_transfer(app) -> None:
    context, page, ids = app
    context.show(2)  # Transfers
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

    rail.selected_index = 3
    rail.on_change(Event())

    assert context.state.view == 3
