from pathlib import Path

from money_man.config import DATABASE_ENV_VAR, database_path, default_database_path


def test_default_path_is_outside_the_repository() -> None:
    repository = Path(__file__).resolve().parents[1]
    path = default_database_path()

    assert path.name == "money_man.sqlite3"
    assert path.parent.name == "financial_database"
    assert repository not in path.parents


def test_environment_variable_overrides_default(tmp_path: Path) -> None:
    configured = tmp_path / "custom.sqlite3"

    assert database_path({DATABASE_ENV_VAR: str(configured)}) == configured.resolve()


def test_blank_environment_variable_uses_default() -> None:
    assert database_path({DATABASE_ENV_VAR: "  "}) == default_database_path()
