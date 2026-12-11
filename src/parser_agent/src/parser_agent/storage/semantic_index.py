from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import engine as engine
from .models import MetadataRecord
from .models import ResearchRecord as ResearchRecord
from .models import SemanticEmbeddingRecord as SemanticEmbeddingRecord


__all__ = [
    "Session",
    "engine",
    "ResearchRecord",
    "SemanticEmbeddingRecord",
    "research_records",
    "find_embedding",
    "all_embeddings",
    "upsert_embedding",
    "index_state",
    "set_index_state",
]


def research_records(session: Session) -> list[ResearchRecord]:
    return list(session.scalars(select(ResearchRecord)).all())


def find_embedding(session: Session, kind: str, identifier: str, model_name: str) -> SemanticEmbeddingRecord | None:
    return session.scalar(select(SemanticEmbeddingRecord).where(
        SemanticEmbeddingRecord.entity_kind == kind,
        SemanticEmbeddingRecord.entity_id == identifier,
        SemanticEmbeddingRecord.model_name == model_name,
    ))


def all_embeddings(session: Session) -> list[SemanticEmbeddingRecord]:
    return list(session.scalars(select(SemanticEmbeddingRecord)).all())


def index_state(session: Session, model_name: str) -> str | None:
    record = session.get(MetadataRecord, f"semantic_index:{model_name}")
    return record.value if record is not None else None


def set_index_state(session: Session, model_name: str, content_hash: str) -> None:
    session.merge(MetadataRecord(key=f"semantic_index:{model_name}", value=content_hash))


def upsert_embedding(session: Session, document: dict, model_name: str, vector: list[float]) -> None:
    existing = find_embedding(session, document["kind"], document["id"], model_name)
    if existing is not None:
        existing.content_hash = document["content_hash"]
        existing.vector = vector
        return
    session.add(SemanticEmbeddingRecord(
        entity_kind=document["kind"],
        entity_id=document["id"],
        content_hash=document["content_hash"],
        model_name=model_name,
        vector=vector,
    ))
