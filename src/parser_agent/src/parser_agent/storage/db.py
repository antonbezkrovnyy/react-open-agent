from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from threading import RLock

from sqlalchemy import create_engine, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from parser_agent.config import Settings

from .migrations import migrate
from .models import MetadataRecord


@lru_cache(maxsize=4)
def engine_for(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True)


# Alembic EnvironmentContext использует process-global proxy `script`: параллельные
# migrate в tool calls иначе завершаются KeyError('script') в _remove_proxy.
# После успешной инициализации обычные sessions не повторяют миграции. Test fixtures,
# намеренно меняющие схему/revision, обязаны вызвать reset_schema_cache().
_SCHEMA_LOCK = RLock()
_SCHEMA_READY: set[str] = set()


def reset_schema_cache() -> None:
    """Invalidate process-local schema readiness after intentional schema/revision changes."""
    with _SCHEMA_LOCK:
        _SCHEMA_READY.clear()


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
        schema_key = self._engine.url.render_as_string(hide_password=True)
        if schema_key in _SCHEMA_READY:
            return
        with _SCHEMA_LOCK:
            if schema_key in _SCHEMA_READY:
                return
            migrate(self._engine)
            with self.session() as session:
                session.execute(pg_insert(MetadataRecord).values(
                    key="active_release", value="0",
                ).on_conflict_do_nothing(index_elements=[MetadataRecord.key]))
                session.execute(pg_insert(MetadataRecord).values(
                    key="registry_format", value="bricks-v1",
                ).on_conflict_do_update(
                    index_elements=[MetadataRecord.key], set_={"value": "bricks-v1"},
                ))
                session.commit()
            _SCHEMA_READY.add(schema_key)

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


@contextmanager
def session_scope() -> Iterator[Session]:
    with default_session_factory().session_scope() as session:
        yield session


def utc_datetime() -> datetime:
    return datetime.now(timezone.utc)


def try_advisory_lock(session: Session, name: str) -> bool:
    """Non-blocking singleton for autonomous workers on one registry partition."""
    return bool(session.execute(
        text("SELECT pg_try_advisory_lock(hashtext(:name))"), {"name": name},
    ).scalar())


def advisory_unlock(session: Session, name: str) -> None:
    session.execute(text("SELECT pg_advisory_unlock(hashtext(:name))"), {"name": name})


def advisory_xact_lock(session: Session, name: str) -> None:
    """Serialize a short transaction across processes; release is automatic on commit/rollback."""
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:name))"), {"name": name})
