"""Taxonomy-owned database connections, sessions and migration initialization."""

from collections.abc import Iterator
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
    """Return an ISO-8601 UTC timestamp for portable persistent records."""
    return utc_datetime().isoformat()


def utc_datetime() -> datetime:
    """Return an aware UTC timestamp for lease-bearing records."""
    return datetime.now(timezone.utc)


def as_utc_datetime(value: datetime | str) -> datetime:
    """Normalize persisted naive datetimes and ISO strings to aware UTC."""
    parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def insert_for(session: Session, model: type):
    """Return the SQLite/PostgreSQL INSERT construct supporting ON CONFLICT."""
    return sqlite_insert(model) if session.get_bind().dialect.name == "sqlite" else pg_insert(model)


def database_url() -> str:
    """Resolve only an explicit taxonomy store; no implicit local SQLite fallback."""
    url = os.getenv("TAXONOMY_DATABASE_URL", DEFAULT_DATABASE_URL)
    if not url:
        raise RuntimeError("TAXONOMY_DATABASE_URL is required")
    return url


@lru_cache(maxsize=8)
def engine_for(url: str) -> Engine:
    """Create and cache an engine for one explicit URL."""
    return create_engine(url, pool_pre_ping=True)


def engine() -> Engine:
    """Return the engine selected by the current environment."""
    return engine_for(database_url())


class Base(DeclarativeBase):
    """Declarative base containing only taxonomy-owned persistent records."""


SCHEMA_LOCK = threading.RLock()
SCHEMA_READY: set[str] = set()
_ADVISORY_LOCKS: dict[str, threading.Lock] = {}
_ADVISORY_LOCKS_GUARD = threading.Lock()


def try_advisory_lock(session: Session, name: str) -> bool:
    """Serialize analysis leaders on PostgreSQL or with a process lock on SQLite."""
    if session.get_bind().dialect.name == "postgresql":
        return bool(session.execute(
            text("SELECT pg_try_advisory_lock(hashtext(:name))"), {"name": name},
        ).scalar())
    with _ADVISORY_LOCKS_GUARD:
        lock = _ADVISORY_LOCKS.setdefault(name, threading.Lock())
    return lock.acquire(blocking=False)


def advisory_unlock(session: Session, name: str) -> None:
    """Release a leader lock acquired by try_advisory_lock."""
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_unlock(hashtext(:name))"), {"name": name})
        return
    with _ADVISORY_LOCKS_GUARD:
        lock = _ADVISORY_LOCKS.get(name)
    if lock is not None and lock.locked():
        lock.release()


def ensure_schema() -> None:
    """Run owned Alembic migrations once per URL and seed registry metadata."""
    from taxonomy_agent.storage.migrations import migrate

    url = database_url()
    if url in SCHEMA_READY:
        return
    with SCHEMA_LOCK:
        if url in SCHEMA_READY:
            return
        target = engine()
        migrate(target)
        from taxonomy_agent.storage.models import TaxonomyMetadataRecord

        with Session(target) as session:
            session.execute(insert_for(session, TaxonomyMetadataRecord).values(
                key="active_release", value="0",
            ).on_conflict_do_nothing(index_elements=[TaxonomyMetadataRecord.key]))
            session.execute(insert_for(session, TaxonomyMetadataRecord).values(
                key="registry_format", value="taxonomy-v1",
            ).on_conflict_do_update(
                index_elements=[TaxonomyMetadataRecord.key],
                set_={"value": "taxonomy-v1"},
            ))
            session.execute(insert_for(session, TaxonomyMetadataRecord).values(
                key="factory_active_release", value="0",
            ).on_conflict_do_nothing(index_elements=[TaxonomyMetadataRecord.key]))
            session.commit()
        SCHEMA_READY.add(url)


@contextmanager
def session_scope() -> Iterator[Session]:
    """Commit a complete unit of work or roll it back on every exception."""
    ensure_schema()
    with Session(engine()) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
