"""Picking files to import. Every picker runs as a background task, where an error would
otherwise be lost: it is shown instead.

The desktop app gets the chosen files' paths. The browser version gets their content
instead (a browser never gives a file's location): it is written to a private temporary
folder, imported from there, and the folder is deleted when the import's dialog closes
(saved or cancelled). A folder left behind (the app stopped meanwhile) is deleted at the next
import."""

import logging
import shutil
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

import flet as ft

from ..config import import_folder, import_subfolder
from .shell import AppContext

logger = logging.getLogger(__name__)

TEMP_PREFIX = "money_man_import_"
STALE_SECONDS = 3600  # a temporary folder older than this is a leftover

NO_CONTENT = "The browser sent no content for the chosen file(s): pick them again."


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
    the import's preview). Cancelling does nothing; anything else that goes wrong is said."""
    web = bool(getattr(ctx.page, "web", False))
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
