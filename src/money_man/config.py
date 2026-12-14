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


def default_workbook_path() -> Path:
    """The source workbook in the PC folder next to the repository."""
    return _REPOSITORY_ROOT.parent / "Net Worth Data" / "Personal_Finance.xlsm"
