"""Подключение к БД нормализатора: движок, сессии, идемпотентная схема.

Создание движка умеет только этот модуль (`engine_for`/`engine`); модели таблиц —
в `models.py`, прогон alembic — в `migrations.py`.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
import os
import threading

from sqlalchemy import create_engine, text
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session
from sqlalchemy.types import JSON


JSON_VALUE = JSON().with_variant(JSONB, "postgresql")
DEFAULT_DATABASE_URL = ""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def utc_datetime() -> datetime:
    return datetime.now(timezone.utc)


def as_utc_datetime(value: datetime | str) -> datetime:
    """Return an aware UTC value at SQLite/Python boundaries."""
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def insert_for(session: Session, model):
    """Dialect-compatible INSERT with PostgreSQL/SQLite ON CONFLICT support."""
    return sqlite_insert(model) if session.get_bind().dialect.name == "sqlite" else pg_insert(model)


def database_url() -> str:
    """Require an explicit store; never create a local SQLite file implicitly."""
    url = os.getenv("NORMALIZATION_DATABASE_URL", DEFAULT_DATABASE_URL)
    if not url:
        raise RuntimeError("NORMALIZATION_DATABASE_URL is required")
    return url


@lru_cache(maxsize=4)
def engine_for(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True)


def engine() -> Engine:
    return engine_for(database_url())


class Base(DeclarativeBase):
    pass


SCHEMA_LOCK = threading.RLock()
SCHEMA_READY = set()
_ADVISORY_LOCKS: dict[str, threading.Lock] = {}
_ADVISORY_LOCKS_GUARD = threading.Lock()


def try_advisory_lock(session: Session, name: str) -> bool:
    """Non-blocking singleton guard for autonomous workers on one registry partition."""
    if session.get_bind().dialect.name == "postgresql":
        return bool(session.execute(
            text("SELECT pg_try_advisory_lock(hashtext(:name))"), {"name": name},
        ).scalar())
    with _ADVISORY_LOCKS_GUARD:
        lock = _ADVISORY_LOCKS.setdefault(name, threading.Lock())
    return lock.acquire(blocking=False)


def advisory_unlock(session: Session, name: str) -> None:
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_unlock(hashtext(:name))"), {"name": name})
        return
    with _ADVISORY_LOCKS_GUARD:
        lock = _ADVISORY_LOCKS.get(name)
    if lock is not None and lock.locked():
        lock.release()


def ensure_schema() -> None:
    from normalization_agent.storage.migrations import migrate

    url = database_url()
    target = engine()
    if url in SCHEMA_READY:
        return
    with SCHEMA_LOCK:
        if url in SCHEMA_READY:
            return
        migrate(target)
        from normalization_agent.storage.models import NormalizationMetadataRecord

        with Session(target) as session:
            session.execute(insert_for(session, NormalizationMetadataRecord).values(
                key="active_release", value="0",
            ).on_conflict_do_nothing(index_elements=[NormalizationMetadataRecord.key]))
            session.execute(insert_for(session, NormalizationMetadataRecord).values(
                key="registry_format", value="normalization-v2",
            ).on_conflict_do_update(
                index_elements=[NormalizationMetadataRecord.key],
                set_={"value": "normalization-v2"},
            ))
            session.commit()
        SCHEMA_READY.add(url)


@contextmanager
def session_scope():
    ensure_schema()
    with Session(engine()) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
