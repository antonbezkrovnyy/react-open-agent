"""Persistence-only CRUD for per-model taxonomy vectors and index state."""

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from taxonomy_agent.domain.models.search import TaxonomyDocument
from taxonomy_agent.storage.db import insert_for
from taxonomy_agent.storage.models import TaxonomyMetadataRecord, TaxonomySemanticEmbeddingRecord


def find_embedding(
    session: Session,
    document_id: str,
    model_name: str,
) -> TaxonomySemanticEmbeddingRecord | None:
    """Find one model-scoped vector by stable document identifier."""
    return session.get(TaxonomySemanticEmbeddingRecord, (document_id, model_name))


def all_embeddings(session: Session, model_name: str) -> list[TaxonomySemanticEmbeddingRecord]:
    """Load all vectors for exactly one embedding model."""
    return list(session.scalars(select(TaxonomySemanticEmbeddingRecord).where(
        TaxonomySemanticEmbeddingRecord.model_name == model_name,
    )).all())


def count_embeddings(session: Session, model_name: str) -> int:
    """Count persisted documents for one model without loading vectors."""
    value = session.scalar(select(func.count()).select_from(TaxonomySemanticEmbeddingRecord).where(
        TaxonomySemanticEmbeddingRecord.model_name == model_name,
    ))
    return int(value or 0)


def index_state(session: Session, model_name: str) -> str | None:
    """Read the canonical all-document state hash for one model."""
    record = session.get(TaxonomyMetadataRecord, f"semantic_index:{model_name}")
    return record.value if record is not None else None


def set_index_state(session: Session, model_name: str, content_hash: str) -> None:
    """Upsert index state only after all changed vectors were encoded."""
    session.execute(insert_for(session, TaxonomyMetadataRecord).values(
        key=f"semantic_index:{model_name}", value=content_hash,
    ).on_conflict_do_update(
        index_elements=[TaxonomyMetadataRecord.key],
        set_={"value": content_hash},
    ))


def delete_missing_documents(session: Session, model_name: str, document_ids: set[str]) -> None:
    """Remove vectors no longer present in the active canonical corpus."""
    session.execute(delete(TaxonomySemanticEmbeddingRecord).where(
        TaxonomySemanticEmbeddingRecord.model_name == model_name,
        TaxonomySemanticEmbeddingRecord.document_id.not_in(document_ids),
    ))


def upsert_embedding(
    session: Session,
    document: TaxonomyDocument,
    model_name: str,
    vector: list[float],
) -> None:
    """Persist one document content hash and vector using dialect-native upsert."""
    session.execute(insert_for(session, TaxonomySemanticEmbeddingRecord).values(
        document_id=document.id,
        model_name=model_name,
        content_hash=document.content_hash,
        vector=vector,
    ).on_conflict_do_update(
        index_elements=[
            TaxonomySemanticEmbeddingRecord.document_id,
            TaxonomySemanticEmbeddingRecord.model_name,
        ],
        set_={"content_hash": document.content_hash, "vector": vector},
    ))
