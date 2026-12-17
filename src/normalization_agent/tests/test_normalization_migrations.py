from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import Engine

from normalization_agent.storage import migrations
from normalization_agent.storage.migrations import migrate


def _downgrade(target: Engine, revision: str) -> None:
    config = Config()
    config.set_main_option("script_location", str(Path(migrations.__file__).resolve().parents[1] / "migrations"))
    config.set_main_option("version_table", "normalization_alembic_version")
    with target.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, revision)


def test_alembic_concurrency_indexes_round_trip(tmp_path):
    target = create_engine(f"sqlite:///{tmp_path.as_posix()}/migration-roundtrip.db")
    try:
        migrate(target, "head")
        indexes = {
            name
            for table in ("normalization_feedback", "extraction_requirements")
            for index in inspect(target).get_indexes(table)
            for name in [index["name"]]
        }
        assert "uq_normalization_feedback_open_dedup" in indexes
        assert "uq_extraction_requirements_dedup_key" in indexes

        _downgrade(target, "0004")
        indexes = {
            name
            for table in ("normalization_feedback", "extraction_requirements")
            for index in inspect(target).get_indexes(table)
            for name in [index["name"]]
        }
        assert "uq_normalization_feedback_open_dedup" not in indexes
        assert "uq_extraction_requirements_dedup_key" not in indexes

        migrate(target, "head")
        migrate(target, "base")
        assert "normalization_metadata" not in inspect(target).get_table_names()
        migrate(target, "head")
        assert "normalization_metadata" in inspect(target).get_table_names()
    finally:
        target.dispose()
