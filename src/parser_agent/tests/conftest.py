import os

import pytest

# Дефолтный URL для тестовой БД (если не задан через окружение)
DEFAULT_TEST_DB_URL = "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"

# Устанавливаем дефолт, если переменная не задана
if not os.getenv("PARSER_DATABASE_URL"):
    os.environ["PARSER_DATABASE_URL"] = DEFAULT_TEST_DB_URL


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
    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "lexical")
    from parser_agent.services import runtime as registry_storage

    target = registry_storage.engine()
    registry_storage.Base.metadata.drop_all(target)
    with target.begin() as connection:
        connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    registry_storage.Base.metadata.create_all(target)
    yield registry_storage
    registry_storage.Base.metadata.drop_all(target)
    with target.begin() as connection:
        connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
