"""Alembic environment bound to the caller's migration connection."""

from alembic import context
from sqlalchemy import MetaData
from sqlalchemy.engine import Connection


config = context.config
target_metadata = MetaData()


def run_migrations_online() -> None:
    """Run migrations on the transaction and optional advisory lock owned by the runner."""
    connection: Connection = config.attributes["connection"]
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table="runtime_gateway_alembic_version",
        transactional_ddl=True,
    )
    with context.begin_transaction():
        context.run_migrations()


run_migrations_online()
