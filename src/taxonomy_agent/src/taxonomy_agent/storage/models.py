"""ORM persistence records; domain meaning remains in taxonomy_agent.domain."""

from sqlalchemy import Boolean, Integer, String, Text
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
