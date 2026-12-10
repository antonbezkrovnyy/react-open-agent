import os

import pytest


def pytest_collection_modifyitems(items):
    for item in items:
        if "postgres_registry" in item.fixturenames:
            item.add_marker(pytest.mark.db)


@pytest.fixture
def postgres_registry(monkeypatch):
    url = os.getenv("PARSER_DATABASE_URL")
    if not url:
        pytest.fail("PARSER_DATABASE_URL is required; use the isolated parser_test database")
    if not url.rstrip("/").endswith("/parser_test"):
        pytest.fail("Tests refuse to reset a non-test database; expected .../parser_test")
    monkeypatch.setenv("PARSER_DATABASE_URL", url)
    monkeypatch.setenv("NORMALIZATION_DATABASE_URL", url)
    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "lexical")
    from parser_registry.services import runtime as registry_storage
    from normalization_registry import database as normalization_database
    from normalization_registry import storage as normalization_storage
    normalization_database.SCHEMA_READY.clear()
    target = registry_storage.engine()
    registry_storage.Base.metadata.drop_all(target)
    normalization_storage.Base.metadata.drop_all(target)
    with target.begin() as connection:
        connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
        connection.exec_driver_sql("DROP TABLE IF EXISTS normalization_alembic_version")
    registry_storage.Base.metadata.create_all(target)
    normalization_storage.Base.metadata.create_all(target)
    yield registry_storage
    registry_storage.Base.metadata.drop_all(target)
    normalization_storage.Base.metadata.drop_all(target)
    with target.begin() as connection:
        connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
        connection.exec_driver_sql("DROP TABLE IF EXISTS normalization_alembic_version")
    normalization_database.SCHEMA_READY.clear()
