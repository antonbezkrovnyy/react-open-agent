"""Gateway-owned database connections and migration initialization."""

from contextlib import contextmanager
from functools import lru_cache
import threading

from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.types import JSON


JSON_VALUE = JSON().with_variant(JSONB, "postgresql")


@lru_cache(maxsize=8)
def engine_for(url: str) -> Engine:
    """Create a runtime-state pool only for the supported explicit PostgreSQL DSN."""
    if not url.startswith("postgresql+psycopg://"):
        raise ValueError("runtime_database_url_requires_postgresql")
    return create_engine(url, pool_pre_ping=True)


SCHEMA_LOCK = threading.RLock()
SCHEMA_READY: set[str] = set()


def ensure_schema(url: str) -> None:
    """Run only Gateway-owned Alembic migrations once per process and DSN."""
    if url in SCHEMA_READY:
        return
    with SCHEMA_LOCK:
        if url in SCHEMA_READY:
            return
        from .migrations import migrate

        migrate(engine_for(url))
        SCHEMA_READY.add(url)


@contextmanager
def session_scope(url: str):
    """Commit one runtime audit unit or roll it back completely."""
    ensure_schema(url)
    with Session(engine_for(url)) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
