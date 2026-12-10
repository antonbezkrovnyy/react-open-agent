from contextlib import contextmanager
from datetime import datetime, timezone
from functools import lru_cache
import os
from pathlib import Path
import threading

from alembic import command
from alembic.config import Config
from sqlalchemy import Boolean, Integer, String, Text, create_engine, inspect
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.types import JSON


JSON_VALUE = JSON().with_variant(JSONB, "postgresql")
DEFAULT_DATABASE_URL = "sqlite:///normalization.db"


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def utc_datetime() -> datetime:
    return datetime.now(timezone.utc)


def database_url() -> str:
    return os.getenv("NORMALIZATION_DATABASE_URL", DEFAULT_DATABASE_URL)


@lru_cache(maxsize=4)
def engine_for(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True)


def engine() -> Engine:
    return engine_for(database_url())


class Base(DeclarativeBase):
    pass


class NormalizationMetadataRecord(Base):
    __tablename__ = "normalization_metadata"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(String)


class NormalizationReleaseRecord(Base):
    __tablename__ = "normalization_releases"
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String, unique=True)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    parser_release: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[str] = mapped_column(String)


class ExtractionRequirementRecord(Base):
    __tablename__ = "extraction_requirements"
    requirement_id: Mapped[str] = mapped_column(String, primary_key=True)
    dedup_key: Mapped[str] = mapped_column(String)
    parser_id: Mapped[str] = mapped_column(String)
    field: Mapped[str] = mapped_column(String)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    status: Mapped[str] = mapped_column(String)
    revision: Mapped[int] = mapped_column(Integer)
    base_parser_release: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


class NormalizationDraftRecord(Base):
    __tablename__ = "normalization_drafts"
    draft_id: Mapped[str] = mapped_column(String, primary_key=True)
    base_release: Mapped[int] = mapped_column(Integer)
    parser_release: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    status: Mapped[str] = mapped_column(String)
    report: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


class NormalizationEvidenceRecord(Base):
    __tablename__ = "normalization_evidence"
    evidence_id: Mapped[str] = mapped_column(String, primary_key=True)
    parser_id: Mapped[str] = mapped_column(String)
    parser_release: Mapped[int] = mapped_column(Integer)
    parser_schema_version: Mapped[str] = mapped_column(String)
    raw: Mapped[str] = mapped_column(Text)
    captures: Mapped[dict] = mapped_column(JSON_VALUE)
    parser_trace: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    context: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    expected: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    source: Mapped[str] = mapped_column(String, default="parser")
    created_at: Mapped[str] = mapped_column(String)


class NormalizationResearchRecord(Base):
    __tablename__ = "normalization_research"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    evidence_id: Mapped[str] = mapped_column(String)
    parser_id: Mapped[str] = mapped_column(String)
    base_release: Mapped[int] = mapped_column(Integer)
    parser_release: Mapped[int] = mapped_column(Integer)
    task: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String)
    response: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    response_ru: Mapped[dict | None] = mapped_column(JSON_VALUE, nullable=True)
    model_metrics: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    draft_id: Mapped[str | None] = mapped_column(String, nullable=True)
    release: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


class NormalizationFeedbackRecord(Base):
    __tablename__ = "normalization_feedback"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dedup_key: Mapped[str] = mapped_column(String)
    category: Mapped[str] = mapped_column(String)
    summary: Mapped[str] = mapped_column(String)
    evidence: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    blocking: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String, default="open")
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_agent: Mapped[str] = mapped_column(String, default="")
    proposed_contract: Mapped[str] = mapped_column(Text, default="")
    details: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


class NormalizationDreamRunRecord(Base):
    __tablename__ = "normalization_dream_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    applied: Mapped[bool] = mapped_column(Boolean, default=False)
    base_release: Mapped[int] = mapped_column(Integer)
    parser_release: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String)
    report: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    created_at: Mapped[str] = mapped_column(String)


class NormalizationSemanticEmbeddingRecord(Base):
    __tablename__ = "normalization_semantic_embeddings"
    entity_kind: Mapped[str] = mapped_column(String, primary_key=True)
    entity_id: Mapped[str] = mapped_column(String, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String)
    model_name: Mapped[str] = mapped_column(String)
    vector: Mapped[list] = mapped_column(JSON_VALUE)


def migrate(target: Engine, revision: str = "head") -> None:
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parent / "migrations"))
    config.set_main_option("version_table", "normalization_alembic_version")
    with target.begin() as connection:
        config.attributes["connection"] = connection
        if revision == "base":
            command.downgrade(config, revision)
        else:
            command.upgrade(config, revision)


SCHEMA_LOCK = threading.RLock()
SCHEMA_READY = set()


def ensure_schema() -> None:
    url = database_url()
    target = engine()
    if url in SCHEMA_READY and inspect(target).has_table("normalization_alembic_version"):
        return
    with SCHEMA_LOCK:
        if url in SCHEMA_READY and inspect(target).has_table("normalization_alembic_version"):
            return
        migrate(target)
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
