"""Isolated PostgreSQL registry helpers for durable operations integration tests."""

from contextlib import contextmanager
import os

from normalization_agent.storage import db
from normalization_agent.storage.db import Session, engine, ensure_schema
from normalization_agent.storage.models import NormalizationMetadataRecord


@contextmanager
def postgres_registry(tmp_path, monkeypatch):
    """Use the per-test isolated PostgreSQL DSN and own only its schema lifecycle."""
    del tmp_path, monkeypatch  # The autouse isolated database fixture owns creation and teardown.
    db.SCHEMA_READY.discard(os.environ["NORMALIZATION_DATABASE_URL"])
    target = engine()
    ensure_schema()
    with Session(target) as session:
        # Keep metadata seeding explicit for legacy tests that read it before another service call.
        session.merge(NormalizationMetadataRecord(key="active_release", value="0"))
        session.merge(NormalizationMetadataRecord(key="registry_format", value="normalization-v2"))
        session.commit()
    try:
        yield target
    finally:
        db.SCHEMA_READY.discard(os.environ["NORMALIZATION_DATABASE_URL"])
        target.dispose()
