"""Isolated runtime configuration and per-test PostgreSQL databases."""

from collections.abc import Iterator
import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from runtime_gateway.storage.db import SCHEMA_READY, engine_for


def pytest_collection_modifyitems(items):
    for item in items:
        item.add_marker(pytest.mark.cross_agent)


@pytest.fixture
def postgres_database_url() -> Iterator[str]:
    """Create and later remove only one uniquely named test database on the authorized test cluster."""
    base = make_url(os.getenv(
        "PARSER_DATABASE_URL",
        "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test",
    ))
    if base.drivername != "postgresql+psycopg" or base.database != "parser_test":
        pytest.fail("Gateway tests require the isolated .../parser_test cluster")
    name = f"runtime_gateway_test_{uuid4().hex}"
    url = base.set(database=name).render_as_string(hide_password=False)
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
        yield url
        engine_for(url).dispose()
        SCHEMA_READY.discard(url)
        with admin.connect() as connection:
            connection.exec_driver_sql(f'DROP DATABASE "{name}"')
    finally:
        admin.dispose()


@pytest.fixture(autouse=True)
def isolate_runtime_mode(monkeypatch, request):
    """Keep ambient modes/files out of tests; DB-marked tests get their own PostgreSQL database."""
    monkeypatch.setenv("RUNTIME_TAXONOMY_MODE", "factory")
    monkeypatch.setenv("TAXONOMY_MODE", "factory")
    if request.node.get_closest_marker("db") is not None:
        selected = request.getfixturevalue("postgres_database_url")
    else:
        # Config-only tests never open this URL; it merely satisfies required-field validation.
        selected = "postgresql+psycopg://unused:unused@127.0.0.1/unused"
    monkeypatch.setenv("RUNTIME_STATE_DATABASE_URL", selected)
