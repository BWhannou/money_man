"""Picking files to import. Every picker runs as a background task, where an error would
otherwise be lost: it is shown instead.

The desktop app gets the chosen files' paths. The browser version gets their content
instead (a browser never gives a file's location): it is written to a private temporary
folder, imported from there, and the folder is deleted when the import's dialog closes
(saved or cancelled). A folder left behind (the app stopped meanwhile) is deleted at the next
import.

A browser also cannot open its dialog in a given folder. So in the browser version an import
first lists the files of its own folder of "Net Worth Data", read by the app on this
computer, newest first; "Browse..." opens the browser's dialog for a file elsewhere."""

import logging
import shutil
import tempfile
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import flet as ft

from ..config import import_folder, import_subfolder
from .shell import AppContext

logger = logging.getLogger(__name__)

TEMP_PREFIX = "money_man_import_"
STALE_SECONDS = 3600  # a temporary folder older than this is a leftover

NO_CONTENT = "The browser sent no content for the chosen file(s): pick them again."
LISTED = 40  # files listed from a folder, newest first


def _temp_root() -> Path:
    return Path(tempfile.gettempdir())


def remove_leftovers(root: Path | None = None, now: float | None = None) -> int:
    """Delete temporary import folders left behind; returns how many."""
    root = root or _temp_root()
    now = time.time() if now is None else now
    removed = 0
    for folder in root.glob(f"{TEMP_PREFIX}*"):
        try:
            if folder.is_dir() and now - folder.stat().st_mtime > STALE_SECONDS:
                shutil.rmtree(folder, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    return removed


def _copies(files: list, root: Path | None = None) -> tuple[Path, list[Path]] | None:
    """Write the files' content into a new private temporary folder (their own names, no
    folders); None when the browser sent no content."""
    if not files or any(f.bytes is None for f in files):
        return None
    folder = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX, dir=root))
    paths = []
    for f in files:
        path = folder / (Path(f.name).name or "file")
        path.write_bytes(f.bytes)
        paths.append(path)
    return folder, paths


async def import_files(
    ctx: AppContext,
    title: str,
    extensions: list[str],
    then: Callable[[list[Path]], None],
    multiple: bool = False,
    start_in: str | None = None,
) -> None:
    """Ask for files in the import folder, then hand their paths to ``then`` (which opens
    the import's preview). Cancelling does nothing; anything else that goes wrong is said.
    In the browser, the files of ``start_in`` are listed first (a browser's dialog cannot
    open there)."""
    web = bool(getattr(ctx.page, "web", False))
    if web and start_in:
        folder = import_subfolder(start_in)
        found = folder_files(folder, extensions)
        if found:
            _folder_dialog(ctx, title, folder, found, then, multiple, extensions)
            return
    await _browse(ctx, title, extensions, then, multiple, start_in, web)


def folder_files(folder: Path, extensions: list[str]) -> list[Path]:
    """The folder's files (its subfolders too) with these extensions, newest first."""
    wanted = {f".{e.lower()}" for e in extensions}
    files = [
        p
        for p in folder.rglob("*")
        if p.is_file() and p.suffix.lower() in wanted and not p.name.startswith(("~$", "."))
    ]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)[:LISTED]


def _folder_dialog(
    ctx: AppContext,
    title: str,
    folder: Path,
    files: list[Path],
    then: Callable[[list[Path]], None],
    multiple: bool,
    extensions: list[str],
) -> None:
    """The folder's files to tick (one or several), with "Browse..." for any other."""
    boxes: list[tuple[ft.Checkbox, Path]] = []
    for path in files:
        when = datetime.fromtimestamp(path.stat().st_mtime)
        box = ft.Checkbox(label=f"{path.relative_to(folder)}   ({when:%d.%m.%Y})", value=False)
        boxes.append((box, path))
    if not multiple:

        def only_one(e: Any) -> None:
            if e.control.value:
                for other, _ in boxes:
                    if other is not e.control:
                        other.value = False
                ctx.page.update()

        for box, _ in boxes:
            box.on_change = only_one

    def open_chosen(_: Any) -> None:
        paths = [path for box, path in boxes if box.value]
        if not paths:
            ctx.notify("Tick a file first, or Browse... for another one.", error=True)
            return
        ctx.close(dialog)
        _open(ctx, then, paths, None)

    def browse(_: Any) -> None:
        ctx.close(dialog)
        web = bool(getattr(ctx.page, "web", False))
        ctx.page.run_task(_browse, ctx, title, extensions, then, multiple, None, web)

    dialog = ft.AlertDialog(
        modal=True,
        title=ft.Text(title),
        content=ft.Column(
            [
                ft.Text(
                    f"In {folder.name}, newest first"
                    + (" (tick one or several)" if multiple else ""),
                    size=12,
                ),
                *[box for box, _ in boxes],
            ],
            tight=True,
            spacing=4,
            width=560,
            height=min(40 + 40 * len(boxes), 480),  # short for a few files, scrolls past 11
            scroll=ft.ScrollMode.AUTO,
        ),
        actions=[
            ft.TextButton(content="Browse...", icon=ft.Icons.FOLDER_OPEN, on_click=browse),
            ft.TextButton(content="Cancel", on_click=lambda _: ctx.close(dialog)),
            ft.FilledButton(content="Import", icon=ft.Icons.UPLOAD_FILE, on_click=open_chosen),
        ],
    )
    ctx.page.show_dialog(dialog)


async def _browse(
    ctx: AppContext,
    title: str,
    extensions: list[str],
    then: Callable[[list[Path]], None],
    multiple: bool,
    start_in: str | None,
    web: bool,
) -> None:
    """The system's (or the browser's) file dialog."""
    picker = ft.FilePicker()
    added = picker not in ctx.page.services
    if added:
        ctx.page.services.append(picker)
    try:
        files = await picker.pick_files(
            dialog_title=title,
            initial_directory=str(import_subfolder(start_in) if start_in else import_folder()),
            allowed_extensions=extensions,
            allow_multiple=multiple,
            with_data=web,
        )
    except Exception as error:  # noqa: BLE001 - shown rather than lost in the task
        logger.exception("File picker failed")
        ctx.notify(f"The file picker failed: {error}", error=True)
        return
    finally:
        if added and picker in ctx.page.services:
            ctx.page.services.remove(picker)
    if not files:
        return  # cancelled
    files = files if multiple else files[:1]
    folder: Path | None = None
    paths = [Path(f.path) for f in files if f.path]
    if len(paths) < len(files):  # the browser version: no paths, the content instead
        remove_leftovers()
        copied = _copies(files)
        if copied is None:
            ctx.notify(NO_CONTENT, error=True)
            return
        folder, paths = copied
    _open(ctx, then, paths, folder)


def _open(
    ctx: AppContext, then: Callable[[list[Path]], None], paths: list[Path], folder: Path | None
) -> None:
    """Open the import's preview; ``folder`` (the browser's copies) is deleted once it is
    closed."""

    def clean_up() -> None:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)

    before = ctx.last_form
    try:
        then(paths)
    except Exception as error:  # noqa: BLE001 - shown rather than lost in the task
        logger.exception("Import preview failed")
        ctx.notify(f"Could not open {paths[0].name}: {error}", error=True)
        clean_up()
        return
    opened = ctx.last_form
    if opened is not None and opened is not before and opened.open:
        ctx.when_closed(opened, clean_up)  # the preview still reads the file
    else:
        clean_up()
