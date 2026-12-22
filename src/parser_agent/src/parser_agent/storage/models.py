from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import JSON


JSON_VALUE = JSON().with_variant(JSONB, "postgresql")


class Base(DeclarativeBase):
    pass


class MetadataRecord(Base):
    __tablename__ = "parser_metadata"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(String)


class ReleaseRecord(Base):
    __tablename__ = "parser_releases"
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String, unique=True)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DraftRecord(Base):
    __tablename__ = "parser_drafts"
    draft_id: Mapped[str] = mapped_column(String, primary_key=True)
    base_release: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    status: Mapped[str] = mapped_column(String)
    report: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CaseRecord(Base):
    __tablename__ = "parser_cases"
    case_id: Mapped[str] = mapped_column(String, primary_key=True)
    raw: Mapped[str] = mapped_column(Text)
    base_release: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String, default="open")
    research_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payload: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FeedbackRecord(Base):
    __tablename__ = "parser_feedback"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dedup_key: Mapped[str] = mapped_column(String)
    category: Mapped[str] = mapped_column(String)
    summary: Mapped[str] = mapped_column(String)
    evidence: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    blocking: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(String, default="open")
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    resolution: Mapped[str | None] = mapped_column(String, nullable=True)
    agent: Mapped[str] = mapped_column(String, default="parser")
    target_agent: Mapped[str] = mapped_column(String, default="")
    proposed_contract: Mapped[str] = mapped_column(String, default="")
    details: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index(
            "uq_parser_feedback_open_dedup",
            "dedup_key",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
    )


class ExchangeMessageRecord(Base):
    __tablename__ = "parser_exchange_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    signature: Mapped[str] = mapped_column(String, unique=True, index=True)
    kind: Mapped[str] = mapped_column(String)
    sender: Mapped[str] = mapped_column(String)
    recipient: Mapped[str] = mapped_column(String)
    subject: Mapped[str] = mapped_column(String)
    payload: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    blocking: Mapped[bool] = mapped_column(Boolean, default=False)
    evidence: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    proposed_contract: Mapped[str] = mapped_column(String, default="")
    request_id: Mapped[str | None] = mapped_column(String, nullable=True)
    ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    resolution: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SemanticEmbeddingRecord(Base):
    __tablename__ = "parser_semantic_embeddings"
    entity_kind: Mapped[str] = mapped_column(String, primary_key=True)
    entity_id: Mapped[str] = mapped_column(String, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String)
    model_name: Mapped[str] = mapped_column(String, primary_key=True)
    vector: Mapped[list] = mapped_column(JSON_VALUE)


class LocalizedDescriptionRecord(Base):
    __tablename__ = "parser_localized_descriptions"
    entity_kind: Mapped[str] = mapped_column(String, primary_key=True)
    entity_id: Mapped[str] = mapped_column(String, primary_key=True)
    field_name: Mapped[str] = mapped_column(String, primary_key=True)
    text_en: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DreamRunRecord(Base):
    __tablename__ = "parser_dream_runs"

    dream_run_id: Mapped[str] = mapped_column(String, primary_key=True)
    trigger: Mapped[str] = mapped_column(String)
    mode: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    base_release: Mapped[int] = mapped_column(Integer)
    parser_ids: Mapped[list] = mapped_column(JSON_VALUE)
    evidence: Mapped[list] = mapped_column(JSON_VALUE)
    options: Mapped[dict] = mapped_column(JSON_VALUE)
    report: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    trace_path: Mapped[str] = mapped_column(String)
    metrics: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    error: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DreamArtifactRecord(Base):
    __tablename__ = "parser_dream_artifacts"

    dream_run_id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, primary_key=True)
    path: Mapped[str] = mapped_column(String)
    sha256: Mapped[str] = mapped_column(String)
    content_encoding: Mapped[str] = mapped_column(String)
    content: Mapped[str] = mapped_column(Text)
    bytes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IngestionRecord(Base):
    __tablename__ = "parser_ingestion_outbox"

    ingestion_id: Mapped[str] = mapped_column(String, primary_key=True)
    raw: Mapped[str] = mapped_column(Text)
    target_mode: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    response: Mapped[dict | None] = mapped_column(JSON_VALUE, nullable=True)
    error: Mapped[str | None] = mapped_column(String, nullable=True)
    trace_path: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ObservationTraceRecord(Base):
    __tablename__ = "parser_observation_traces"

    trace_id: Mapped[str] = mapped_column(String, primary_key=True)
    runtime_run_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    case_id: Mapped[str] = mapped_column(String, index=True)
    status: Mapped[str] = mapped_column(String, index=True)
    path: Mapped[str] = mapped_column(String)
    sha256: Mapped[str] = mapped_column(String)
    content_encoding: Mapped[str] = mapped_column(String)
    content: Mapped[str] = mapped_column(Text)
    bytes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class AnalysisRunRecord(Base):
    __tablename__ = "parser_analysis_runs"

    analysis_id: Mapped[str] = mapped_column(String, primary_key=True)
    runtime_run_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    trigger: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    base_release: Mapped[int] = mapped_column(Integer)
    parser_ids: Mapped[list] = mapped_column(JSON_VALUE)
    new_parser_ids: Mapped[list] = mapped_column(JSON_VALUE)
    trace_ids: Mapped[list] = mapped_column(JSON_VALUE)
    feedback_ids: Mapped[list] = mapped_column(JSON_VALUE)
    report: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    metrics: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    error: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AnalysisFindingRecord(Base):
    __tablename__ = "parser_analysis_findings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    analysis_id: Mapped[str] = mapped_column(String, index=True)
    finding_id: Mapped[str] = mapped_column(String)
    category: Mapped[str] = mapped_column(String)
    evidence: Mapped[dict] = mapped_column(JSON_VALUE)
    problem: Mapped[str] = mapped_column(Text)
    minimal_change: Mapped[str] = mapped_column(Text)
    required_tests: Mapped[list] = mapped_column(JSON_VALUE)
    affected_packages: Mapped[list] = mapped_column(JSON_VALUE)
    confidence: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("uq_parser_analysis_findings_run_identity", "analysis_id", "finding_id", unique=True),
    )


class ExtractionRequirementRecord(Base):
    __tablename__ = "parser_extraction_requirements"

    requirement_id: Mapped[str] = mapped_column(String, primary_key=True)
    dedup_key: Mapped[str] = mapped_column(String, unique=True, index=True)
    parent_requirement_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    runtime_run_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    parser_id: Mapped[str] = mapped_column(String, index=True)
    field: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, index=True)
    revision: Mapped[int] = mapped_column(Integer)
    base_parser_release: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ResearchRecord(Base):
    __tablename__ = "parser_research"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    response: Mapped[dict] = mapped_column(JSON_VALUE)
    report: Mapped[dict | None] = mapped_column(JSON_VALUE, nullable=True)
    response_ru: Mapped[dict | None] = mapped_column(JSON_VALUE, nullable=True)
    report_ru: Mapped[dict | None] = mapped_column(JSON_VALUE, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
