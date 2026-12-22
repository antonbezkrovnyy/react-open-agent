"""ORM-таблицы нормализатора. Форма данных — в доменных моделях, здесь только хранилище."""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from normalization_agent.storage.db import Base, JSON_VALUE


class NormalizationCaseRecord(Base):
    __tablename__ = "normalization_cases"
    case_id: Mapped[str] = mapped_column(String, primary_key=True)
    parser_id: Mapped[str] = mapped_column(String)
    raw: Mapped[str] = mapped_column(Text)
    base_release: Mapped[int] = mapped_column(Integer)
    parser_release: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String, default="open")
    research_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payload: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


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
    __table_args__ = (
        Index("uq_extraction_requirements_dedup_key", "dedup_key", unique=True),
    )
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


class TransformationRequirementRecord(Base):
    __tablename__ = "normalization_transformation_requirements"

    requirement_id: Mapped[str] = mapped_column(String, primary_key=True)
    dedup_key: Mapped[str] = mapped_column(String, unique=True, index=True)
    parent_requirement_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    runtime_run_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    parser_requirement_id: Mapped[str | None] = mapped_column(String, nullable=True)
    parser_id: Mapped[str] = mapped_column(String, index=True)
    semantic_capability: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, index=True)
    revision: Mapped[int] = mapped_column(Integer)
    base_parser_release: Mapped[int] = mapped_column(Integer)
    base_normalization_release: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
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


class NormalizationTraceRecord(Base):
    __tablename__ = "normalization_traces"
    trace_id: Mapped[str] = mapped_column(String, primary_key=True)
    runtime_run_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    case_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    research_id: Mapped[str | None] = mapped_column(String, nullable=True)
    parser_id: Mapped[str] = mapped_column(String, index=True)
    status: Mapped[str] = mapped_column(String, index=True)
    parser_release: Mapped[int] = mapped_column(Integer)
    normalization_release: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String)
    content_encoding: Mapped[str] = mapped_column(String)
    content: Mapped[str] = mapped_column(Text)
    bytes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[str] = mapped_column(String)


class NormalizationAnalysisRunRecord(Base):
    __tablename__ = "normalization_analysis_runs"
    analysis_id: Mapped[str] = mapped_column(String, primary_key=True)
    runtime_run_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    trigger: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, index=True)
    base_release: Mapped[int] = mapped_column(Integer)
    parser_ids: Mapped[list] = mapped_column(JSON_VALUE)
    new_parser_ids: Mapped[list] = mapped_column(JSON_VALUE)
    trace_ids: Mapped[list] = mapped_column(JSON_VALUE)
    feedback_ids: Mapped[list] = mapped_column(JSON_VALUE)
    report: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    error: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[str] = mapped_column(String)
    finished_at: Mapped[str | None] = mapped_column(String, nullable=True)


class NormalizationAnalysisFindingRecord(Base):
    __tablename__ = "normalization_analysis_findings"
    __table_args__ = (
        Index("uq_normalization_analysis_findings_run_identity", "analysis_id", "finding_id", unique=True),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    finding_id: Mapped[str] = mapped_column(String)
    analysis_id: Mapped[str] = mapped_column(String, index=True)
    category: Mapped[str] = mapped_column(String)
    problem: Mapped[str] = mapped_column(Text)
    minimal_change: Mapped[str] = mapped_column(Text)
    required_tests: Mapped[list] = mapped_column(JSON_VALUE)
    affected_packages: Mapped[list] = mapped_column(JSON_VALUE)
    confidence: Mapped[str] = mapped_column(String)
    evidence: Mapped[dict] = mapped_column(JSON_VALUE)
    created_at: Mapped[str] = mapped_column(String)


class NormalizationFeedbackRecord(Base):
    __tablename__ = "normalization_feedback"
    __table_args__ = (
        Index(
            "uq_normalization_feedback_open_dedup",
            "dedup_key",
            unique=True,
            sqlite_where=text("status = 'open'"),
            postgresql_where=text("status = 'open'"),
        ),
    )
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
    __table_args__ = (
        Index("uq_normalization_dream_runs_uuid", "dream_run_id", unique=True),
        Index("ix_normalization_dream_runs_task", "task_key", "mode", "created_at"),
    )
    # Integer PK remains for compatibility with the original lightweight history.
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dream_run_id: Mapped[str] = mapped_column(String, nullable=True)
    task_key: Mapped[str] = mapped_column(String, default="")
    applied: Mapped[bool] = mapped_column(Boolean, default=False)
    trigger: Mapped[str] = mapped_column(String, default="manual")
    mode: Mapped[str] = mapped_column(String, default="apply")
    base_release: Mapped[int] = mapped_column(Integer)
    parser_release: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String)
    options: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    manifest: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    report: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    metrics: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    trace_path: Mapped[str] = mapped_column(String, default="")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_of: Mapped[str | None] = mapped_column(String, nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String, nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class NormalizationDreamArtifactRecord(Base):
    __tablename__ = "normalization_dream_artifacts"
    dream_run_id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, primary_key=True)
    path: Mapped[str] = mapped_column(String)
    sha256: Mapped[str] = mapped_column(String)
    content_encoding: Mapped[str] = mapped_column(String)
    content: Mapped[str] = mapped_column(Text)
    bytes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class NormalizationIngestionRecord(Base):
    __tablename__ = "normalization_ingestion_outbox"
    __table_args__ = (
        Index("ix_normalization_ingestion_due", "status", "next_retry_at", "created_at"),
        Index("ix_normalization_ingestion_lease", "status", "lease_expires_at"),
    )
    ingestion_id: Mapped[str] = mapped_column(String, primary_key=True)
    parser_id: Mapped[str] = mapped_column(String)
    parser_release: Mapped[int] = mapped_column(Integer)
    raw: Mapped[str] = mapped_column(Text)
    context: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    expected: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    task: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String, nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    response: Mapped[dict | None] = mapped_column(JSON_VALUE, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    trace_path: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class NormalizationSemanticEmbeddingRecord(Base):
    __tablename__ = "normalization_semantic_embeddings"
    entity_kind: Mapped[str] = mapped_column(String, primary_key=True)
    entity_id: Mapped[str] = mapped_column(String, primary_key=True)
    model_name: Mapped[str] = mapped_column(String, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String)
    vector: Mapped[list] = mapped_column(JSON_VALUE)
