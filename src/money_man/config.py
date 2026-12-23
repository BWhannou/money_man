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


# Where each kind of file is kept in the import folder, by the screen that imports it
# ("Net Worth Data/README.txt" lists them with examples).
STATEMENTS = "Transactions"
PAYSLIPS = "Cash flow/payslips"
PENSION_CERTIFICATES = "Balance sheet/pension certificates"
UBS_POSITIONS = "Investments/UBS positions exports"
UBS_TRANSACTIONS = "Investments/UBS transaction lists"
PILLAR_3A = "Investments/pillar 3a"
EQUITY_EXPORT = "Equity plan"
EQUITY_SALES = "Equity plan/sales"
ARCHIVE = "Archive"


def import_subfolder(name: str) -> Path:
    """A folder of the import folder (one of the names above); the import folder itself
    when it does not exist."""
    folder = import_folder() / name
    return folder if folder.is_dir() else import_folder()


def default_workbook_path() -> Path:
    """The source workbook (no longer used; kept for the one-time importers)."""
    return import_folder() / ARCHIVE / "Personal_Finance.xlsm"
