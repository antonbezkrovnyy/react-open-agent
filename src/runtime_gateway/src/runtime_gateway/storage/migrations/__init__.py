"""Alembic runner for the independent Gateway runtime-state schema."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import Engine


def migrate(target: Engine, revision: str = "head") -> None:
    """Apply only Gateway-owned migrations under a cross-process PostgreSQL lock."""
    config = Config()
    config.set_main_option(
        "script_location",
        str(Path(__file__).resolve().parent),
    )
    with target.begin() as connection:
        if connection.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('runtime_gateway_schema_migration'))"))
        config.attributes["connection"] = connection
        command.upgrade(config, revision)
