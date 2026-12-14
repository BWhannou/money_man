from decimal import Decimal
from pathlib import Path

from money_man.data.database import MIGRATIONS, Database
from money_man.status import database_status, format_chf


def test_status_of_empty_database(tmp_path: Path) -> None:
    with Database(tmp_path / "money.sqlite3") as database:
        database.migrate()
        status = database_status(database)

    assert status.account_count == 0
    assert status.latest_net_worth is None
    assert len(status.schema_versions) == len(MIGRATIONS)


def test_status_reports_latest_net_worth(loaded_database: Database) -> None:
    status = database_status(loaded_database)

    assert status.account_count == 4
    assert status.snapshot_count == 2
    assert status.latest_snapshot_date == "2026-12-14"
    assert status.latest_net_worth == Decimal("-190830.00")


def test_format_chf_uses_swiss_separator() -> None:
    assert format_chf(Decimal("-190890")) == "CHF -190'890.00"
