"""ORM persistence records; domain meaning remains in taxonomy_agent.domain."""

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from taxonomy_agent.storage.db import Base, JSON_VALUE


class TaxonomyMetadataRecord(Base):
    """Singleton metadata values such as active release and semantic index state."""

    __tablename__ = "taxonomy_metadata"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(String)


class TaxonomyReleaseRecord(Base):
    """One immutable, monotonically numbered full taxonomy snapshot."""

    __tablename__ = "taxonomy_releases"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String)
    normalization_release: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    created_at: Mapped[str] = mapped_column(String)


class TaxonomyDraftRecord(Base):
    """One content-identified version-zero candidate and its publication report."""

    __tablename__ = "taxonomy_drafts"

    draft_id: Mapped[str] = mapped_column(String, primary_key=True)
    base_release: Mapped[int] = mapped_column(Integer)
    normalization_release: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    status: Mapped[str] = mapped_column(String)
    report: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


class TaxonomyFactoryReleaseRecord(Base):
    """One immutable, monotonically numbered model-authored Factory snapshot."""

    __tablename__ = "taxonomy_factory_releases"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    created_at: Mapped[str] = mapped_column(String)


class TaxonomyFactoryDraftRecord(Base):
    """One exact Factory draft, its base identity and terminal publication state."""

    __tablename__ = "taxonomy_factory_drafts"

    draft_id: Mapped[str] = mapped_column(String, primary_key=True)
    base_release: Mapped[int] = mapped_column(Integer)
    base_content_hash: Mapped[str] = mapped_column(String)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    status: Mapped[str] = mapped_column(String)
    report: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


class TaxonomyFactoryRecordStateRecord(Base):
    """Per-tenant record archive identity and retryable ClickHouse Core persistence state."""

    __tablename__ = "taxonomy_factory_record_states"

    tenant_id: Mapped[str] = mapped_column(String, primary_key=True)
    record_id: Mapped[str] = mapped_column(String, primary_key=True)
    schema_version: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String)
    state: Mapped[str] = mapped_column(String)
    failure: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


class TaxonomyFactoryMaterializationRecord(Base):
    """One immutable lazy module projection generation and its current physical state."""

    __tablename__ = "taxonomy_factory_materializations"

    generation_id: Mapped[str] = mapped_column(String, primary_key=True)
    file_id: Mapped[str] = mapped_column(String)
    tenant_id: Mapped[str] = mapped_column(String)
    module_name: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)
    factory_release: Mapped[int] = mapped_column(Integer)
    factory_content_hash: Mapped[str] = mapped_column(String)
    module_content_hash: Mapped[str] = mapped_column(String)
    schema_content_hash: Mapped[str] = mapped_column(String)
    range_start: Mapped[str] = mapped_column(String)
    range_end: Mapped[str] = mapped_column(String)
    source_set_hash: Mapped[str] = mapped_column(String)
    physical_sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    iceberg_table: Mapped[str | None] = mapped_column(String, nullable=True)
    snapshot_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    row_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    min_received: Mapped[str | None] = mapped_column(String, nullable=True)
    max_received: Mapped[str | None] = mapped_column(String, nullable=True)
    state: Mapped[str] = mapped_column(String)
    failure: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


class TaxonomySemanticEmbeddingRecord(Base):
    """One complete-taxonomy document vector scoped to an embedding model."""

    __tablename__ = "taxonomy_semantic_embeddings"

    document_id: Mapped[str] = mapped_column(String, primary_key=True)
    model_name: Mapped[str] = mapped_column(String, primary_key=True)
    content_hash: Mapped[str] = mapped_column(String)
    vector: Mapped[list] = mapped_column(JSON_VALUE)


class TaxonomyCaseRecord(Base):
    """One persistent normalized-event case and its model-writable form."""

    __tablename__ = "taxonomy_cases"

    case_id: Mapped[str] = mapped_column(String, primary_key=True)
    parser_id: Mapped[str] = mapped_column(String, index=True)
    raw: Mapped[str] = mapped_column(Text)
    base_release: Mapped[int] = mapped_column(Integer)
    parser_release: Mapped[int] = mapped_column(Integer)
    normalization_release: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String, index=True)
    research_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


class TaxonomyResearchRecord(Base):
    """One durable per-run taxonomy investigation and its complete result."""

    __tablename__ = "taxonomy_research"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(String, unique=True, index=True)
    case_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    parser_id: Mapped[str] = mapped_column(String, index=True)
    base_release: Mapped[int] = mapped_column(Integer)
    parser_release: Mapped[int] = mapped_column(Integer)
    normalization_release: Mapped[int] = mapped_column(Integer)
    task: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, index=True)
    observation: Mapped[dict] = mapped_column(JSON_VALUE)
    response: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    model_metrics: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    draft_id: Mapped[str | None] = mapped_column(String, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


class TaxonomyMpXpArtifactRecord(Base):
    """Immutable downloadable XP bytes linked to one validated publication."""

    __tablename__ = "taxonomy_mp_xp_artifacts"
    __table_args__ = (
        Index(
            "uq_taxonomy_mp_xp_artifact_release_parser",
            "taxonomy_release",
            "parser_id",
            unique=True,
        ),
    )

    artifact_id: Mapped[str] = mapped_column(String, primary_key=True)
    case_id: Mapped[str] = mapped_column(String, index=True)
    research_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    runtime_run_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    parser_id: Mapped[str] = mapped_column(String, index=True)
    parser_release: Mapped[int] = mapped_column(Integer)
    normalization_release: Mapped[int] = mapped_column(Integer)
    taxonomy_release: Mapped[int] = mapped_column(Integer, index=True)
    taxonomy: Mapped[str] = mapped_column(String)
    formula_sha256: Mapped[str] = mapped_column(String, index=True)
    graph_sha256: Mapped[str] = mapped_column(String)
    formula: Mapped[bytes] = mapped_column(LargeBinary)
    graph: Mapped[bytes] = mapped_column(LargeBinary)
    validation: Mapped[dict] = mapped_column(JSON_VALUE)
    created_at: Mapped[str] = mapped_column(String)


class TaxonomySemanticRequirementRecord(Base):
    """Durable semantic requirement and its upstream/final closing lineage."""

    __tablename__ = "taxonomy_semantic_requirements"

    requirement_id: Mapped[str] = mapped_column(String, primary_key=True)
    dedup_key: Mapped[str] = mapped_column(String, unique=True, index=True)
    upstream_requirement_id: Mapped[str | None] = mapped_column(String, nullable=True)
    runtime_run_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    parser_id: Mapped[str] = mapped_column(String, index=True)
    semantic_capability: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String, index=True)
    revision: Mapped[int] = mapped_column(Integer)
    base_parser_release: Mapped[int] = mapped_column(Integer)
    base_normalization_release: Mapped[int] = mapped_column(Integer)
    base_taxonomy_release: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)


class TaxonomyTraceRecord(Base):
    """One compressed taxonomy trace linked to an external runtime run and local research."""

    __tablename__ = "taxonomy_traces"

    trace_id: Mapped[str] = mapped_column(String, primary_key=True)
    runtime_run_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    case_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    research_id: Mapped[str | None] = mapped_column(String, nullable=True)
    parser_id: Mapped[str] = mapped_column(String, index=True)
    status: Mapped[str] = mapped_column(String, index=True)
    parser_release: Mapped[int] = mapped_column(Integer)
    normalization_release: Mapped[int] = mapped_column(Integer)
    taxonomy_release: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String)
    content_encoding: Mapped[str] = mapped_column(String)
    content: Mapped[str] = mapped_column(Text)
    bytes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[str] = mapped_column(String)


class TaxonomyAnalysisRunRecord(Base):
    """One deterministic read-only analysis run and its evidence snapshot."""

    __tablename__ = "taxonomy_analysis_runs"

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


class TaxonomyAnalysisFindingRecord(Base):
    """One typed finding with durable trace or feedback evidence."""

    __tablename__ = "taxonomy_analysis_findings"
    __table_args__ = (
        Index("uq_taxonomy_analysis_findings_run_identity", "analysis_id", "finding_id", unique=True),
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


class TaxonomyIngestionRecord(Base):
    """One typed normalized observation with durable retry and lease state."""

    __tablename__ = "taxonomy_ingestion_outbox"
    __table_args__ = (
        Index("ix_taxonomy_ingestion_due", "status", "next_retry_at", "created_at"),
        Index("ix_taxonomy_ingestion_lease", "status", "lease_expires_at"),
    )

    ingestion_id: Mapped[str] = mapped_column(String, primary_key=True)
    mode: Mapped[str] = mapped_column(String, index=True)
    normalized: Mapped[dict] = mapped_column(JSON_VALUE)
    parser_release: Mapped[int] = mapped_column(Integer)
    normalization_release: Mapped[int] = mapped_column(Integer)
    factory_record: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    task: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String, index=True)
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


class TaxonomyDreamRunRecord(Base):
    """One durable taxonomy maintenance attempt with a fenced lease."""

    __tablename__ = "taxonomy_dream_runs"
    __table_args__ = (
        Index("ix_taxonomy_dream_task", "task_key", "mode", "created_at"),
        Index("ix_taxonomy_dream_lease", "status", "lease_expires_at"),
    )

    dream_run_id: Mapped[str] = mapped_column(String, primary_key=True)
    task_key: Mapped[str] = mapped_column(String)
    trigger: Mapped[str] = mapped_column(String)
    mode: Mapped[str] = mapped_column(String)
    registry_mode: Mapped[str] = mapped_column(String)
    base_release: Mapped[int] = mapped_column(Integer)
    normalization_release: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String, index=True)
    options: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    manifest: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    report: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    metrics: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    trace_path: Mapped[str] = mapped_column(String)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_of: Mapped[str | None] = mapped_column(String, nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String, nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TaxonomyDreamArtifactRecord(Base):
    """Compressed immutable artifact payload retained independently of run metadata."""

    __tablename__ = "taxonomy_dream_artifacts"

    dream_run_id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, primary_key=True)
    path: Mapped[str] = mapped_column(String)
    sha256: Mapped[str] = mapped_column(String)
    content_encoding: Mapped[str] = mapped_column(String)
    content: Mapped[str] = mapped_column(Text)
    bytes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TaxonomyFeedbackRecord(Base):
    """Structured capability or runner feedback emitted during taxonomy runs."""

    __tablename__ = "taxonomy_feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dedup_key: Mapped[str] = mapped_column(String, unique=True)
    run_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    case_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    category: Mapped[str] = mapped_column(String, index=True)
    summary: Mapped[str] = mapped_column(Text)
    evidence: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    blocking: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(String, index=True)
    occurrences: Mapped[int] = mapped_column(Integer)
    proposed_contract: Mapped[str] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    resolution: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String)
    updated_at: Mapped[str] = mapped_column(String)
