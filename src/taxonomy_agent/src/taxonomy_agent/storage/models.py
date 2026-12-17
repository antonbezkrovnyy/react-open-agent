"""ORM persistence records; domain meaning remains in taxonomy_agent.domain."""

from sqlalchemy import Integer, String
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
