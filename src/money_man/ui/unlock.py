"""The passcode screen another device sees before the app (money_man.access)."""

from collections.abc import Callable
from pathlib import Path

import flet as ft

from ..access import (
    ATTEMPTS,
    DEVICE_PREFERENCE,
    PASSCODE_KEY,
    check_passcode,
    passcode_set,
    recognise_device,
    remember_device,
)
from ..data.database import Database
from ..data.repository import Repository
from .overview import TEXT_PRIMARY, TEXT_SECONDARY

PASSCODE_FIELD = "Passcode"
REMEMBER = "Remember this device"


def _read(path: Path, action: Callable[[Repository], object]):
    with Database(path) as database:
        return action(Repository(database))


async def unlock(page: ft.Page, path: Path, start: Callable[[], None]) -> None:
    """Start the app once the device is recognised or enters the passcode."""
    preferences = ft.SharedPreferences()
    page.services.append(preferences)
    address = page.client_ip or ""
    try:
        kept = await preferences.get(DEVICE_PREFERENCE)
    except Exception:  # noqa: BLE001 - no storage in this browser: ask the passcode
        kept = None
    if isinstance(kept, str) and _read(path, lambda r: recognise_device(r, kept)):
        start()
        return
    if not _read(path, passcode_set):
        page.add(
            _card(
                [
                    ft.Text("Phone access is not set up.", color=TEXT_PRIMARY),
                    ft.Text(
                        "On the computer running Money Man: Data, Phone access.",
                        size=13,
                        color=TEXT_SECONDARY,
                    ),
                ]
            )
        )
        return

    field = ft.TextField(
        label=PASSCODE_FIELD,
        password=True,
        can_reveal_password=True,
        autofocus=True,
        width=280,
    )
    remember = ft.Checkbox(label=REMEMBER, value=False)
    message = ft.Text("", size=13, color=ft.Colors.RED_700)

    async def submit(_=None) -> None:
        wait = ATTEMPTS.locked_for(address)
        if wait:
            message.value = f"Too many wrong tries. Try again in {wait} seconds."
            page.update()
            return
        stored = _read(path, lambda r: r.get_setting(PASSCODE_KEY))
        if not check_passcode(stored if isinstance(stored, str) else None, field.value or ""):
            ATTEMPTS.failed(address)
            field.value = ""
            message.value = "Wrong passcode."
            page.update()
            return
        ATTEMPTS.succeeded(address)
        if remember.value:
            kept = _read(path, lambda r: remember_device(r, page.client_user_agent))
            try:
                await preferences.set(DEVICE_PREFERENCE, str(kept))
            except Exception:  # noqa: BLE001 - not kept: the passcode is asked next time
                pass
        start()

    field.on_submit = submit
    page.add(
        _card(
            [
                ft.Text("Money Man", size=22, weight=ft.FontWeight.BOLD, color=TEXT_PRIMARY),
                ft.Text("Enter the passcode set on your computer.", size=13, color=TEXT_SECONDARY),
                field,
                remember,
                ft.FilledButton(content="Unlock", on_click=submit),
                message,
            ]
        )
    )


def _card(controls: list[ft.Control]) -> ft.Control:
    return ft.Container(
        ft.Column(controls, spacing=12, tight=True),
        padding=24,
        alignment=ft.Alignment.TOP_CENTER,
    )
