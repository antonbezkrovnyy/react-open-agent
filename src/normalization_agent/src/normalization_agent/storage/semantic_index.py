"""Хранилище семантического индекса: эмбеддинги сущностей, состояние индекса, research-записи.

Только CRUD над таблицами; encode, сравнение векторов и fallback-политика — в services.semantic.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from normalization_agent.storage.models import (
    NormalizationMetadataRecord,
    NormalizationResearchRecord,
    NormalizationSemanticEmbeddingRecord,
)


def research_records(session: Session) -> list[NormalizationResearchRecord]:
    return list(session.scalars(select(NormalizationResearchRecord)).all())


def find_embedding(session: Session, kind: str, identifier: str, model_name: str) -> NormalizationSemanticEmbeddingRecord | None:
    return session.scalar(select(NormalizationSemanticEmbeddingRecord).where(
        NormalizationSemanticEmbeddingRecord.entity_kind == kind,
        NormalizationSemanticEmbeddingRecord.entity_id == identifier,
        NormalizationSemanticEmbeddingRecord.model_name == model_name,
    ))


def all_embeddings(session: Session) -> list[NormalizationSemanticEmbeddingRecord]:
    return list(session.scalars(select(NormalizationSemanticEmbeddingRecord)).all())


def index_state(session: Session, model_name: str) -> str | None:
    record = session.get(NormalizationMetadataRecord, f"semantic_index:{model_name}")
    return record.value if record is not None else None


def set_index_state(session: Session, model_name: str, content_hash: str) -> None:
    session.merge(NormalizationMetadataRecord(key=f"semantic_index:{model_name}", value=content_hash))


def upsert_embedding(session: Session, document: dict, model_name: str, vector: list) -> None:
    record = session.get(NormalizationSemanticEmbeddingRecord, (document["kind"], document["id"]))
    if record is None:
        session.add(NormalizationSemanticEmbeddingRecord(
            entity_kind=document["kind"],
            entity_id=document["id"],
            content_hash=document["content_hash"],
            model_name=model_name,
            vector=vector,
        ))
    else:
        record.content_hash = document["content_hash"]
        record.model_name = model_name
        record.vector = vector
