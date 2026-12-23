import asyncio
from pathlib import Path
from typing import Any

import flet as ft
import pytest
from test_ui_headless import app, find, press, view, walk  # noqa: F401

from money_man import access
from money_man.data.database import Database
from money_man.data.repository import Repository
from money_man.ui import unlock as unlock_module


@pytest.fixture
def repo(tmp_path: Path):
    database = Database(tmp_path / "access.sqlite3")
    database.migrate()
    yield Repository(database)
    database.close()


def test_this_computer_is_local_and_others_are_not() -> None:
    for address in (None, "", "127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost"):
        assert access.is_local(address)
    for address in ("192.168.1.50", "10.0.0.2", "::ffff:192.168.1.50", "fe80::1", "phone"):
        assert not access.is_local(address)


def test_the_passcode_is_stored_as_a_salted_hash(repo: Repository) -> None:
    with pytest.raises(access.AccessError, match="at least 6"):
        access.set_passcode(repo, "12345", "12345")
    with pytest.raises(access.AccessError, match="differ"):
        access.set_passcode(repo, "open sesame", "open sesam")
    access.set_passcode(repo, "open sesame", "open sesame")
    stored = repo.get_setting(access.PASSCODE_KEY)
    assert stored and "open sesame" not in stored and stored.startswith("scrypt$")
    assert access.check_passcode(stored, "open sesame")
    assert not access.check_passcode(stored, "open sesamE")
    assert not access.check_passcode("garbage", "open sesame")
    assert access.hash_passcode("same") != access.hash_passcode("same")  # salted


def test_remembered_devices(repo: Repository) -> None:
    access.set_passcode(repo, "open sesame", "open sesame")
    phone = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0) AppleWebKit Version/18 Mobile Safari/604"
    kept = access.remember_device(repo, phone)
    [device] = access.devices(repo)
    assert device.name == "iPhone, Safari" and kept.split(".")[1] not in device.key_hash
    assert access.recognise_device(repo, kept)
    assert not access.recognise_device(repo, device.id + ".wrong key")
    assert not access.recognise_device(repo, None)

    access.set_passcode(repo, "new phrase", "new phrase")  # a new passcode forgets devices
    assert access.devices(repo) == [] and not access.recognise_device(repo, kept)
    kept = access.remember_device(repo, phone)
    access.forget_device(repo, kept.split(".")[0])
    assert not access.recognise_device(repo, kept)
    kept = access.remember_device(repo, phone)
    access.remove_passcode(repo)  # no passcode: nobody else gets in
    assert not access.recognise_device(repo, kept)


def test_wrong_tries_lock_the_address() -> None:
    now = [0.0]
    attempts = access.Attempts(clock=lambda: now[0])
    for _ in range(access.MAX_FAILURES):
        assert attempts.locked_for("phone") == 0
        attempts.failed("phone")
    assert attempts.locked_for("phone") == access.LOCK_SECONDS + 1
    assert attempts.locked_for("laptop") == 0
    now[0] = access.LOCK_SECONDS + 1
    assert attempts.locked_for("phone") == 0


def test_phone_option_needs_a_passcode(repo: Repository, monkeypatch) -> None:
    from money_man import app as app_module

    monkeypatch.setenv(
        "MONEY_MAN_DB", str(repo.connection.execute("PRAGMA database_list").fetchone()[2])
    )
    monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(app_module.ft, "run", lambda target, **kw: calls.append(kw))
    with pytest.raises(SystemExit, match="Set a passcode first"):
        app_module.run_web(["--phone"])
    access.set_passcode(repo, "open sesame", "open sesame")
    app_module.run_web(["--phone", "--port", "9001"])
    assert calls == [{"view": ft.AppView.WEB_BROWSER, "port": 9001, "host": None}]
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    with pytest.raises(SystemExit, match="FORWARDED_ALLOW_IPS"):
        app_module.run_web(["--phone"])


class FakePreferences:
    stored: dict[str, Any] = {}

    async def get(self, key: str) -> Any:
        return self.stored.get(key)

    async def set(self, key: str, value: Any) -> bool:
        self.stored[key] = value
        return True


class Phone:
    client_ip = "192.168.1.50"
    client_user_agent = "Mozilla/5.0 (Linux; Android 15) Chrome/131.0 Mobile Safari/537.36"

    def __init__(self) -> None:
        self.controls: list[ft.Control] = []
        self.services: list[Any] = []

    def add(self, *controls: ft.Control) -> None:
        self.controls += controls

    def update(self) -> None:
        pass


def test_another_device_unlocks_with_the_passcode(repo: Repository, monkeypatch) -> None:
    path = Path(repo.connection.execute("PRAGMA database_list").fetchone()[2])
    FakePreferences.stored = {}
    monkeypatch.setattr(unlock_module.ft, "SharedPreferences", FakePreferences)
    monkeypatch.setattr(unlock_module, "ATTEMPTS", access.Attempts())
    started: list[bool] = []

    def visit() -> Phone:
        phone = Phone()
        asyncio.run(unlock_module.unlock(phone, path, lambda: started.append(True)))  # type: ignore[arg-type]
        return phone

    texts = [str(c.value) for c in walk(visit().controls[0]) if isinstance(c, ft.Text)]
    assert "Phone access is not set up." in texts and not started

    access.set_passcode(repo, "open sesame", "open sesame")
    phone = visit()
    field = find(phone.controls[0], ft.TextField, unlock_module.PASSCODE_FIELD)
    field.value = "wrong one"
    asyncio.run(field.on_submit(None))
    assert not started
    assert "Wrong passcode." in [
        str(c.value) for c in walk(phone.controls[0]) if isinstance(c, ft.Text)
    ]

    field.value = "open sesame"
    find(phone.controls[0], ft.Checkbox, unlock_module.REMEMBER).value = True
    asyncio.run(field.on_submit(None))
    assert started == [True] and access.devices(repo)[0].name == "Android, Chrome"

    visit()  # remembered: in without the passcode
    assert started == [True, True]


def test_phone_access_is_set_on_the_data_screen(app) -> None:  # noqa: F811
    context, page, _ = app
    context.show(view("Data"))
    press(find(context.body.content, ft.OutlinedButton, "Set a passcode"))
    find(page.open_alert, ft.TextField, "New passcode").value = "open sesame"
    find(page.open_alert, ft.TextField, "The same again").value = "open sesame"
    press(find(page.open_alert, ft.FilledButton, "Save"))
    assert page.last_message == "Passcode saved."
    assert context.read(access.passcode_set)
    texts = [str(c.value) for c in walk(context.body.content) if isinstance(c, ft.Text)]
    assert "Passcode set." in texts


def test_tests_cannot_reach_the_internet() -> None:
    import socket

    import pytest

    with socket.socket() as sock, pytest.raises(RuntimeError, match="network"):
        sock.connect(("192.0.2.1", 443))  # a documentation-only address, never reached
