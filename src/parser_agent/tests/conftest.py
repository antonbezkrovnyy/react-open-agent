import os
import re

import pytest

# Дефолтный URL для тестовой БД (если не задан через окружение)
DEFAULT_TEST_DB_URL = "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55433/parser_test"

# Тестовая БД: parser_test или её xdist-клон parser_test_gwN (каждый воркер
# дропает схему на каждом тесте — клоны нужны, чтобы не толкаться лоб в лоб)
TEST_DB_NAME = re.compile(r"/parser_test(_gw\d+)?$")


def _worker_url(base: str) -> str:
    worker = os.getenv("PYTEST_XDIST_WORKER", "")
    match = re.fullmatch(r"gw(\d+)", worker)
    if match is None:
        return base
    suffixed = f"{base.rstrip('/')}_gw{match.group(1)}"
    return base if base.rstrip("/") == suffixed else suffixed


def _ensure_database(url: str) -> None:
    """Создать тестовую БД, если её нет (CREATE DATABASE в Postgres без IF NOT EXISTS)."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import SQLAlchemyError

    parsed = make_url(url)
    name = parsed.database
    if not name or name == "postgres" or not TEST_DB_NAME.search(url.rstrip("/")):
        return
    admin = create_engine(parsed.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        try:
            with admin.connect() as connection:
                exists = connection.execute(
                    text("select 1 from pg_database where datname = :name"), {"name": name}
                ).scalar()
                if not exists:
                    connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
        except SQLAlchemyError:
            # Non-DB tests must collect without infrastructure. Actual db-marked tests
            # still connect/reset through postgres_registry and fail if DB is unavailable.
            return
    finally:
        admin.dispose()


# Дефолт + xdist-клон воркера (под xdist каждый процесс получает свой parser_test_gwN,
# иначе параллельные воркеры дропают схему друг друга)
_effective_url = _worker_url(os.getenv("PARSER_DATABASE_URL") or DEFAULT_TEST_DB_URL)
_ensure_database(_effective_url)
os.environ["PARSER_DATABASE_URL"] = _effective_url
# Test processes explicitly select native unless a mode-specific suite selected MP.
os.environ["PARSER_TARGET_MODE"] = os.getenv("PARSER_TARGET_MODE", "native")


def pytest_collection_modifyitems(items):
    for item in items:
        if "postgres_registry" in item.fixturenames:
            item.add_marker(pytest.mark.db)
        if item.get_closest_marker("acceptance") is not None:
            item.add_marker(pytest.mark.native)


def _database_guard(url: str | None) -> str:
    if not url:
        pytest.fail("PARSER_DATABASE_URL is required; use the isolated parser_test database")
    if not TEST_DB_NAME.search(url.rstrip("/")):
        pytest.fail("Tests refuse to reset a non-test database; expected .../parser_test(_gwN)?")
    return url


@pytest.fixture(scope="session")
def _registry_schema():
    """Схема пересоздаётся один раз на сессию воркера; между тестами — сброс данных."""
    from parser_agent.services.runtime import runtime as registry_storage
    from parser_agent.storage.db import reset_schema_cache

    reset_schema_cache()
    target = registry_storage.engine()
    registry_storage.Base.metadata.drop_all(target)
    with target.begin() as connection:
        connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    registry_storage.Base.metadata.create_all(target)
    yield registry_storage, target
    registry_storage.Base.metadata.drop_all(target)
    with target.begin() as connection:
        connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")


def _reset_data(registry_storage, target) -> None:
    """Дешёвый «чисто как после create_all»: TRUNCATE вместо drop/create ~30 таблиц.

    Тест, снёсший схему (alembic round-trip), ловится недостачей таблиц — тогда
    create_all (idempotent) и готово. RESTART IDENTITY держит счётчики с нуля,
    как давал старый drop/create.
    """
    from sqlalchemy import inspect as sa_inspect
    from parser_agent.storage.db import reset_schema_cache

    with target.begin() as connection:
        existing = set(sa_inspect(connection).get_table_names())
        connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
        wanted = set(registry_storage.Base.metadata.tables)
        missing = wanted - existing
        if missing:
            registry_storage.Base.metadata.create_all(connection)
            return
        tables = ", ".join(f'"{name}"' for name in sorted(wanted))
        connection.exec_driver_sql(f"TRUNCATE {tables} RESTART IDENTITY CASCADE")
    # Preserve the intentional fresh-revision check once per test, not once per DB call.
    reset_schema_cache()


@pytest.fixture
def postgres_registry(monkeypatch, _registry_schema):
    url = _database_guard(os.getenv("PARSER_DATABASE_URL"))
    monkeypatch.setenv("PARSER_DATABASE_URL", url)
    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "lexical")
    registry_storage, target = _registry_schema
    _reset_data(registry_storage, target)
    yield registry_storage
    _reset_data(registry_storage, target)
