"""Общая тестовая БД: `parser_test` (или xdist-клон воркера) — как в парсере.

Нормализатор читает релизы парсера из той же БД (`services.parser_registry`), поэтому
фикстура держит оба контура; изоляция — раздельными таблицами `normalization_*` и своей
`normalization_alembic_version`. Схема создаётся один раз на сессию воркера, между
тестами — сброс данных; alembic-версии при этом сбрасываются, чтобы `ensure_schema`
обоих пакетов прошёл миграционный путь заново (и заново сеет metadata), как на новой БД.

К БД здесь обращаются только из сессионной фикстуры: прогоны `-m "not db"` не должны
требовать поднятого Postgres (в отличие от env-дефолта парсера, здесь он ленивый).
"""
import os
import re

import pytest

# Дефолтный URL тестовой БД (если не задан через окружение)
DEFAULT_TEST_DB_URL = "postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/parser_test"

# Тестовая БД: parser_test или её xdist-клон parser_test_gwN (каждый воркер
# сбрасывает данные на каждом тесте — клоны нужны, чтобы не толкаться лоб в лоб)
TEST_DB_NAME = re.compile(r"/parser_test(_gw\d+)?$")


def pytest_collection_modifyitems(items):
    for item in items:
        if "postgres_registry" in item.fixturenames:
            item.add_marker(pytest.mark.db)


@pytest.fixture(autouse=True)
def isolate_default_database(monkeypatch, tmp_path, request):
    """Use explicit per-test SQLite except when the PostgreSQL fixture owns the DSN."""
    if "postgres_registry" not in request.fixturenames:
        monkeypatch.setenv("NORMALIZATION_DATABASE_URL", f"sqlite:///{tmp_path / 'default-normalization.db'}")


def _worker_url(base: str) -> str:
    """Для xdist-воркера gwN — клон parser_test_gwN, чтобы воркеры не терли схему друг друга."""
    worker = os.getenv("PYTEST_XDIST_WORKER", "")
    match = re.fullmatch(r"gw(\d+)", worker)
    if match is None:
        return base
    suffixed = f"{base.rstrip('/')}_gw{match.group(1)}"
    return base if base.rstrip("/") == suffixed else suffixed


def _database_guard(url: str | None) -> str:
    if not url:
        pytest.fail("PARSER_DATABASE_URL is required; use the isolated parser_test database")
    if not TEST_DB_NAME.search(url.rstrip("/")):
        pytest.fail("Tests refuse to reset a non-test database; expected .../parser_test(_gwN)?")
    return url


def _ensure_database(url: str) -> None:
    """Создать тестовую БД, если её нет (CREATE DATABASE в Postgres без IF NOT EXISTS)."""
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    parsed = make_url(url)
    name = parsed.database
    if not name or name == "postgres":
        return
    admin = create_engine(parsed.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            exists = connection.execute(
                text("select 1 from pg_database where datname = :name"), {"name": name}
            ).scalar()
            if not exists:
                connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
    finally:
        admin.dispose()


def _drop_versions(connection) -> None:
    connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
    connection.exec_driver_sql("DROP TABLE IF EXISTS normalization_alembic_version")


def _tables():
    from parser_agent.services.runtime import runtime as registry_storage

    from normalization_agent.storage.models import Base

    return set(registry_storage.Base.metadata.tables) | set(Base.metadata.tables)


@pytest.fixture(scope="session")
def _registry_schema():
    """Схема обоих контуров создаётся один раз на сессию воркера; между тестами — сброс данных."""
    from parser_agent.services.runtime import runtime as registry_storage

    from normalization_agent.storage import db as normalization_db
    from normalization_agent.storage.models import Base
    from parser_agent.storage.db import reset_schema_cache

    reset_schema_cache()
    url = _worker_url(os.getenv("PARSER_DATABASE_URL") or DEFAULT_TEST_DB_URL)
    _ensure_database(_database_guard(url))
    os.environ["PARSER_DATABASE_URL"] = url
    target = registry_storage.engine()
    registry_storage.Base.metadata.drop_all(target)
    Base.metadata.drop_all(target)
    with target.begin() as connection:
        _drop_versions(connection)
    registry_storage.Base.metadata.create_all(target)
    Base.metadata.create_all(target)
    normalization_db.SCHEMA_READY.clear()
    yield registry_storage, target
    registry_storage.Base.metadata.drop_all(target)
    Base.metadata.drop_all(target)
    with target.begin() as connection:
        _drop_versions(connection)
    normalization_db.SCHEMA_READY.clear()


def _reset_data(target) -> None:
    """Дешёвый «чисто как после create_all»: TRUNCATE вместо drop/create ~30 таблиц.

    Alembic-версии сбрасываются вместе с данными: `ensure_schema` парсера и
    нормализатора снова проходит ревизии и заново сеет metadata (`active_release`,
    `registry_format`) — как на реальной новой БД. Тест, снёсший схему, ловится
    недостачей таблиц — тогда create_all (idempotent). RESTART IDENTITY держит
    суррогатные id с нуля, как давал старый drop/create.
    """
    from sqlalchemy import inspect as sa_inspect

    from parser_agent.services.runtime import runtime as registry_storage

    from normalization_agent.storage import db as normalization_db
    from normalization_agent.storage.models import Base
    from parser_agent.storage.db import reset_schema_cache

    with target.begin() as connection:
        _drop_versions(connection)
        existing = set(sa_inspect(connection).get_table_names())
        if _tables() - existing:
            registry_storage.Base.metadata.create_all(connection)
            Base.metadata.create_all(connection)
        else:
            tables = ", ".join(f'"{name}"' for name in sorted(_tables()))
            connection.exec_driver_sql(f"TRUNCATE {tables} RESTART IDENTITY CASCADE")
    normalization_db.SCHEMA_READY.clear()
    reset_schema_cache()


@pytest.fixture
def postgres_registry(monkeypatch, _registry_schema):
    url = _database_guard(os.environ["PARSER_DATABASE_URL"])
    monkeypatch.setenv("PARSER_DATABASE_URL", url)
    monkeypatch.setenv("NORMALIZATION_DATABASE_URL", url)
    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "lexical")
    registry_storage, target = _registry_schema
    _reset_data(target)
    yield registry_storage
    _reset_data(target)
