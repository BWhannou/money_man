"""Backups, restore, and CSV export."""

from datetime import datetime
from typing import Any

import flet as ft

from ..data.database import Database
from .overview import GRID, TEXT_SECONDARY
from .shell import AppContext, heading, note, subheading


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
    return controls
