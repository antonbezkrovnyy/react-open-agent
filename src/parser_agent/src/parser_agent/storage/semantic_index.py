from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from .db import engine as engine
from .models import MetadataRecord, ResearchRecord
from .models import SemanticEmbeddingRecord as SemanticEmbeddingRecord


__all__ = [
    "Session",
    "engine",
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
    return session.get(SemanticEmbeddingRecord, (kind, identifier, model_name))


def all_embeddings(session: Session, model_name: str) -> list[SemanticEmbeddingRecord]:
    return list(session.scalars(select(SemanticEmbeddingRecord).where(
        SemanticEmbeddingRecord.model_name == model_name,
    )).all())


def index_state(session: Session, model_name: str) -> str | None:
    record = session.get(MetadataRecord, f"semantic_index:{model_name}")
    return record.value if record is not None else None


def set_index_state(session: Session, model_name: str, content_hash: str) -> None:
    key = f"semantic_index:{model_name}"
    session.execute(pg_insert(MetadataRecord).values(key=key, value=content_hash).on_conflict_do_update(
        index_elements=[MetadataRecord.key],
        set_={"value": content_hash},
    ))


def upsert_embedding(session: Session, document: dict, model_name: str, vector: list[float]) -> None:
    session.execute(pg_insert(SemanticEmbeddingRecord).values(
        entity_kind=document["kind"],
        entity_id=document["id"],
        content_hash=document["content_hash"],
        model_name=model_name,
        vector=vector,
    ).on_conflict_do_update(
        index_elements=[
            SemanticEmbeddingRecord.entity_kind,
            SemanticEmbeddingRecord.entity_id,
            SemanticEmbeddingRecord.model_name,
        ],
        set_={"content_hash": document["content_hash"], "vector": vector},
    ))
