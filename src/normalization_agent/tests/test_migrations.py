"""Real Alembic upgrade/downgrade coverage for durable runs and ingestion."""
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine

from normalization_agent.storage import migrations
from normalization_agent.storage.db import engine
from normalization_agent.storage.migrations import migrate


def _downgrade(target: Engine, revision: str) -> None:
    config = Config()
    config.set_main_option("script_location", str(Path(migrations.__file__).resolve().parents[1] / "migrations"))
    config.set_main_option("version_table", "normalization_alembic_version")
    with target.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, revision)


def _columns(name):
    with engine().begin() as connection:
        return {column["name"] for column in inspect(connection).get_columns(name)}


def test_0006_upgrades_legacy_rows_and_round_trips(postgres_registry):
    added = (
        "dream_run_id", "task_key", "trigger", "mode", "options", "manifest", "metrics",
        "trace_path", "error", "retry_of", "lease_owner", "next_retry_at", "lease_expires_at", "started_at", "finished_at",
    )
    target = engine()
    with target.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS normalization_dream_artifacts"))
        connection.execute(text("DROP TABLE IF EXISTS normalization_ingestion_outbox"))
        connection.execute(text("DROP INDEX IF EXISTS uq_normalization_dream_runs_uuid"))
        connection.execute(text("DROP INDEX IF EXISTS ix_normalization_dream_runs_task"))
        for name in added:
            connection.execute(text(f"ALTER TABLE normalization_dream_runs DROP COLUMN IF EXISTS {name}"))
        connection.execute(text("DROP TABLE IF EXISTS normalization_alembic_version"))
        connection.execute(text("CREATE TABLE normalization_alembic_version (version_num VARCHAR(32) NOT NULL)"))
        connection.execute(text("INSERT INTO normalization_alembic_version (version_num) VALUES ('0005')"))
        connection.execute(text(
            "INSERT INTO normalization_dream_runs "
            "(applied, base_release, parser_release, status, report, created_at) "
            "VALUES (TRUE, 1, 0, 'passed', '{}', NOW())"
        ))

    migrate(target, "0006")
    columns = _columns("normalization_dream_runs")
    assert set(added) <= columns
    with target.begin() as connection:
        legacy = connection.execute(text(
            "SELECT dream_run_id, task_key, mode, status, created_at, finished_at FROM normalization_dream_runs"
        )).one()
        assert legacy.dream_run_id.startswith("legacy-")
        assert legacy.task_key.startswith("legacy:")
        assert legacy.mode == "apply"
        assert legacy.status == "succeeded"
        assert legacy.finished_at == legacy.created_at
        assert inspect(connection).has_table("normalization_dream_artifacts")

    migrate(target, "head")
    with target.begin() as connection:
        assert inspect(connection).has_table("normalization_ingestion_outbox")
    _downgrade(target, "0005")
    assert not set(added) & _columns("normalization_dream_runs")
    with target.begin() as connection:
        assert not inspect(connection).has_table("normalization_dream_artifacts")
        assert not inspect(connection).has_table("normalization_ingestion_outbox")
        assert connection.execute(text("SELECT status FROM normalization_dream_runs")).scalar_one() == "passed"

    migrate(target, "head")
    assert set(added) <= _columns("normalization_dream_runs")
    with target.begin() as connection:
        assert inspect(connection).has_table("normalization_dream_artifacts")
        assert inspect(connection).has_table("normalization_ingestion_outbox")


def test_0006_is_guarded_for_direct_current_metadata(postgres_registry):
    target = engine()
    # The fixture created tables from current metadata but reset Alembic. 0001
    # therefore materializes the new Dream columns before 0006 is reached.
    migrate(target, "head")
    assert "dream_run_id" in _columns("normalization_dream_runs")
    with target.begin() as connection:
        assert inspect(connection).has_table("normalization_dream_artifacts")
        assert inspect(connection).has_table("normalization_ingestion_outbox")

    _downgrade(target, "0005")
    assert "dream_run_id" not in _columns("normalization_dream_runs")
    migrate(target, "head")
    assert "dream_run_id" in _columns("normalization_dream_runs")


def test_0006_legacy_upgrade_round_trip_sqlite(tmp_path):
    target = create_engine(f"sqlite:///{tmp_path.as_posix()}/legacy-dream.db")
    try:
        with target.begin() as connection:
            connection.execute(text(
                "CREATE TABLE normalization_dream_runs ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, applied BOOLEAN NOT NULL, "
                "base_release INTEGER NOT NULL, parser_release INTEGER NOT NULL, "
                "status VARCHAR NOT NULL, report JSON NOT NULL, created_at DATETIME NOT NULL)"
            ))
            connection.execute(text(
                "INSERT INTO normalization_dream_runs "
                "(applied, base_release, parser_release, status, report, created_at) "
                "VALUES (1, 1, 0, 'passed', '{}', CURRENT_TIMESTAMP)"
            ))
            connection.execute(text("CREATE TABLE normalization_alembic_version (version_num VARCHAR(32) NOT NULL)"))
            connection.execute(text("INSERT INTO normalization_alembic_version (version_num) VALUES ('0005')"))

        migrate(target, "0006")
        columns = {column["name"] for column in inspect(target).get_columns("normalization_dream_runs")}
        assert {"dream_run_id", "task_key", "lease_expires_at", "next_retry_at"} <= columns
        with target.begin() as connection:
            row = connection.execute(text(
                "SELECT dream_run_id, task_key, mode, status, created_at, finished_at FROM normalization_dream_runs"
            )).one()
            assert row.dream_run_id == "legacy-1"
            assert row.task_key == "legacy:1"
            assert row.mode == "apply"
            assert row.status == "succeeded"
            assert row.finished_at == row.created_at

        migrate(target, "head")
        assert inspect(target).has_table("normalization_ingestion_outbox")
        _downgrade(target, "0005")
        assert "dream_run_id" not in {
            column["name"] for column in inspect(target).get_columns("normalization_dream_runs")
        }
        with target.begin() as connection:
            assert connection.execute(text("SELECT status FROM normalization_dream_runs")).scalar_one() == "passed"
        migrate(target, "head")
        assert inspect(target).has_table("normalization_dream_artifacts")
        assert inspect(target).has_table("normalization_ingestion_outbox")
    finally:
        target.dispose()
