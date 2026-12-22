from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import Engine


def migrate(target: Engine, revision: str = "head") -> None:
    config = Config()
    config.set_main_option(
        "script_location",
        str(Path(__file__).resolve().parents[1] / "migrations"),
    )
    with target.begin() as connection:
        # PostgreSQL serializes migrations across API/CLI/worker processes, while
        # db._SCHEMA_LOCK protects Alembic's process-global proxy within one process.
        connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('parser_agent_schema_migration'))"))
        config.attributes["connection"] = connection
        if revision == "head":
            command.upgrade(config, revision)
        else:
            command.downgrade(config, revision)
