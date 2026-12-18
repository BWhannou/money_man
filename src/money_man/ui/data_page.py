"""Backups, restore, and CSV export."""

from datetime import datetime
from typing import Any

import flet as ft

from .. import access
from ..data.database import Database
from .overview import GRID, TEXT_SECONDARY
from .shell import AppContext, heading, note, subheading, text_field


def data_page(ctx: AppContext) -> list[ft.Control]:
    with Database(ctx.path) as database:
        backups = database.list_backups()

    def backup_now(_: Any) -> None:
        with Database(ctx.path) as database:
            path = database.backup("manual")
        ctx.notify(f"Backup written: {path.name}")
        ctx.render()

    def export(_: Any) -> None:
        folder = ctx.path.parent / "exports"
        files = ctx.read(lambda r: r.export_csv(folder))
        ctx.notify(f"{len(files)} CSV files written to {folder}")

    def restore(path) -> None:
        def run() -> None:
            from ..data.repository import Repository
            from ..services.flows import refresh_estimated_flows

            try:
                with Database(ctx.path) as database:
                    undo = database.restore(path)
                    database.migrate()
                    refresh_estimated_flows(Repository(database))
            except Exception as error:  # report any failure; the database is unchanged
                ctx.notify(f"Restore failed: {error}", error=True)
                return
            ctx.state.snapshot = None
            ctx.notify(f"Restored {path.name}. Previous state saved as {undo.name}.")
            ctx.render()

        ctx.confirm(
            f"Restore {path.name}?",
            "The database is replaced by this backup. The current state is backed up first, "
            "so the restore can be undone.",
            run,
            "Restore",
        )

    controls: list[ft.Control] = [
        heading("Data"),
        ft.Text(f"Database: {ctx.path}", selectable=True, size=13),
        ft.Row(
            [
                ft.FilledButton(content="Back up now", icon=ft.Icons.BACKUP, on_click=backup_now),
                ft.OutlinedButton(content="Export CSV", icon=ft.Icons.DOWNLOAD, on_click=export),
            ],
            spacing=12,
        ),
        note(
            "Backups are also made automatically before schema updates, imports, restores, and "
            "deletions."
        ),
        ft.Divider(color=GRID),
        subheading(f"Backups ({len(backups)})"),
    ]
    for path in backups[:30]:
        stamp = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        controls.append(
            ft.Row(
                [
                    ft.Text(stamp, width=140, size=13),
                    ft.Text(path.name, width=520, size=12, color=TEXT_SECONDARY),
                    ft.TextButton(
                        content="Restore",
                        icon=ft.Icons.RESTORE,
                        on_click=lambda _, p=path: restore(p),
                    ),
                ]
            )
        )
    if access.is_local(getattr(ctx.page, "client_ip", None)):  # managed from this computer
        controls += phone_access(ctx)
    return controls


def phone_access(ctx: AppContext) -> list[ft.Control]:
    """Set the passcode other devices enter, and forget remembered devices."""
    is_set = ctx.read(access.passcode_set)
    known = ctx.read(access.devices)

    def set_dialog(_: Any) -> None:
        first = text_field("New passcode", width=280)
        again = text_field("The same again", width=280)
        for field in (first, again):
            field.password = True
            field.can_reveal_password = True

        def save() -> bool:
            return (
                ctx.change(
                    lambda r: access.set_passcode(r, first.value or "", again.value or "") or True,
                    "Passcode saved." + (" Remembered devices were forgotten." if known else ""),
                )
                is not None
            )

        ctx.form(
            "Change passcode" if is_set else "Set a passcode",
            [
                first,
                again,
                note(
                    f"At least {access.MIN_LENGTH} characters; a phrase is easier to type and "
                    "harder to guess. Stored only as a hash."
                    + (" Remembered devices will have to enter it again." if known else "")
                ),
            ],
            save,
        )

    controls: list[ft.Control] = [
        ft.Divider(color=GRID),
        subheading("Phone access"),
        note(
            "To open Money Man from your phone on the home Wi-Fi, start it with "
            "money-man-web --phone (without it, only this computer can). The phone enters "
            "this passcode; this computer is never asked. The connection is not encrypted: "
            "use it on your home Wi-Fi only."
        ),
        ft.Row(
            [
                ft.Text(
                    "Passcode set." if is_set else "No passcode: other devices cannot get in.",
                    size=13,
                ),
                ft.OutlinedButton(
                    content="Change passcode" if is_set else "Set a passcode",
                    icon=ft.Icons.PASSWORD,
                    on_click=set_dialog,
                ),
            ]
            + (
                [
                    ft.TextButton(
                        content="Remove passcode",
                        on_click=lambda _: ctx.confirm(
                            "Remove passcode",
                            "Other devices will not be able to get in, and money-man-web "
                            "--phone will not start until a passcode is set again.",
                            lambda: ctx.change(access.remove_passcode, "Passcode removed."),
                            "Remove",
                        ),
                    )
                ]
                if is_set
                else []
            ),
            spacing=12,
        ),
    ]
    if known:
        controls.append(note("Remembered devices (they do not need the passcode):"))
    for device in known:
        controls.append(
            ft.Row(
                [
                    ft.Text(device.name, width=200, size=13),
                    ft.Text(
                        f"added {device.added.replace('T', ' ')}, "
                        f"last seen {device.last_seen.replace('T', ' ')}",
                        width=380,
                        size=12,
                        color=TEXT_SECONDARY,
                    ),
                    ft.TextButton(
                        content="Forget",
                        icon=ft.Icons.DELETE_OUTLINE,
                        on_click=lambda _, d=device: ctx.change(
                            lambda r: access.forget_device(r, d.id),
                            f"{d.name} forgotten: it will be asked the passcode.",
                        ),
                    ),
                ]
            )
        )
    return controls
