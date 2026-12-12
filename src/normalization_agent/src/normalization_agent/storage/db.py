"""Подключение к БД нормализатора: движок, сессии, идемпотентная схема.

Создание движка умеет только этот модуль (`engine_for`/`engine`); модели таблиц —
в `models.py`, прогон alembic — в `migrations.py`.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
import os
import threading

from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session
from sqlalchemy.types import JSON


JSON_VALUE = JSON().with_variant(JSONB, "postgresql")
DEFAULT_DATABASE_URL = "sqlite:///normalization_agent.db"


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def database_url() -> str:
    return os.getenv("NORMALIZATION_DATABASE_URL", DEFAULT_DATABASE_URL)


@lru_cache(maxsize=4)
def engine_for(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True)


def engine() -> Engine:
    return engine_for(database_url())


class Base(DeclarativeBase):
    pass


SCHEMA_LOCK = threading.RLock()
SCHEMA_READY = set()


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
            if session.get(NormalizationMetadataRecord, "active_release") is None:
                session.add(NormalizationMetadataRecord(key="active_release", value="0"))
            session.merge(NormalizationMetadataRecord(key="registry_format", value="normalization-v2"))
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
