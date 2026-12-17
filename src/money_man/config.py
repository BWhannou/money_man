"""Runtime configuration: where the database lives."""

import os
from collections.abc import Mapping
from pathlib import Path

DATABASE_ENV_VAR = "MONEY_MAN_DB"
DATABASE_FILENAME = "money_man.sqlite3"
DATA_FOLDER_NAME = "financial_database"

# src/money_man/config.py -> parents[2] is the repository, parents[3] its parent folder.
_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]


def default_database_path() -> Path:
    """The database file in the PC data folder next to the repository.

    It deliberately sits outside the git repository so that personal data is never committed.
    """
    return _REPOSITORY_ROOT.parent / DATA_FOLDER_NAME / DATABASE_FILENAME


def database_path(environ: Mapping[str, str] | None = None) -> Path:
    """Resolve the database path: ``MONEY_MAN_DB`` if set, otherwise the default."""
    env = os.environ if environ is None else environ
    configured = env.get(DATABASE_ENV_VAR, "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return default_database_path()


def import_folder() -> Path:
    """Where the files to import are kept (statements, payslips, exports): the "Net Worth
    Data" folder next to the repository. The file pickers open there."""
    return _REPOSITORY_ROOT.parent / "Net Worth Data"


def default_workbook_path() -> Path:
    """The source workbook (no longer used; kept for the one-time importers)."""
    return import_folder() / "Personal_Finance.xlsm"
