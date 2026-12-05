from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from parser_registry.config import Settings

from .migrations import migrate
from .models import MetadataRecord


@lru_cache(maxsize=4)
def engine_for(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True)


class SessionFactory:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        target_engine: Engine | None = None,
        session_class: type[Session] = Session,
        schema_initializer: Callable[[], None] | None = None,
    ):
        self._engine = target_engine or engine_for((settings or Settings.from_env()).database_url)
        self._session_class = session_class
        self._schema_initializer = schema_initializer

    @property
    def engine(self) -> Engine:
        return self._engine

    def session(self) -> Session:
        return self._session_class(self._engine)

    def ensure_schema(self) -> None:
        if self._schema_initializer is not None:
            self._schema_initializer()
            return
        migrate(self._engine)
        with self.session() as session:
            if session.get(MetadataRecord, "active_release") is None:
                session.add(MetadataRecord(key="active_release", value="0"))
            session.merge(MetadataRecord(key="registry_format", value="bricks-v1"))
            session.commit()

    @contextmanager
    def session_scope(self) -> Iterator[Session]:
        self.ensure_schema()
        with self.session() as session:
            try:
                yield session
                session.commit()
            except Exception:
                session.rollback()
                raise


@lru_cache(maxsize=1)
def default_session_factory() -> SessionFactory:
    return SessionFactory()


def database_url() -> str:
    return Settings.from_env().database_url


def engine() -> Engine:
    return default_session_factory().engine


def ensure_schema() -> None:
    default_session_factory().ensure_schema()


@contextmanager
def session_scope() -> Iterator[Session]:
    with default_session_factory().session_scope() as session:
        yield session


def utc_datetime() -> datetime:
    return datetime.now(timezone.utc)


def utcnow() -> str:
    return utc_datetime().isoformat()
