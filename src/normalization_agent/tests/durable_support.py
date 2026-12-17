"""Temporary SQLite registry helpers for durable operations integration tests."""
from contextlib import contextmanager

from normalization_agent.storage import db
from normalization_agent.storage.db import Session, engine, engine_for
from normalization_agent.storage.models import Base, NormalizationMetadataRecord


@contextmanager
def sqlite_registry(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path.as_posix()}/durable.db"
    monkeypatch.setenv("NORMALIZATION_DATABASE_URL", url)
    db.SCHEMA_READY.clear()
    target = engine()
    Base.metadata.create_all(target)
    with Session(target) as session:
        session.add(NormalizationMetadataRecord(key="active_release", value="0"))
        session.add(NormalizationMetadataRecord(key="registry_format", value="normalization-v2"))
        session.commit()
    try:
        yield target
    finally:
        db.SCHEMA_READY.clear()
        target.dispose()
        engine_for.cache_clear()
