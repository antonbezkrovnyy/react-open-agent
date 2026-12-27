"""Embedding configuration and atomic persistent indexing for all taxonomy documents."""

import os
import threading

from openai import OpenAI
from sqlalchemy.orm import Session

from agent_core.embedding import encode_many
from parser_agent.config import Settings
from parser_agent.domain.models.primitives import canonical_hash
from taxonomy_agent.domain import explain_error
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.engine.taxonomy import build_taxonomy_documents
from taxonomy_agent.storage import semantic_index


INDEX_LOCK = threading.RLock()


def provider_error_diagnosis(error: Exception) -> str:
    """Expose catalogued provider codes while keeping unexpected exceptions type-only."""
    message = str(error).strip()
    return message if explain_error(message) is not None else type(error).__name__


def semantic_mode() -> str:
    """Resolve taxonomy-local mode without globally disabling a configured provider."""
    return os.getenv("TAXONOMY_SEMANTIC_MODE", os.getenv("PARSER_SEMANTIC_MODE", "auto"))


def model_name() -> str:
    """Resolve the shared embedding model name, or lexical when unconfigured."""
    return Settings.config_value("EMBED_API_MODEL") or "lexical"


def embedding_client(timeout: float = 30.0, max_retries: int = 2):
    """Build the real configured OpenAI-compatible provider when available."""
    if semantic_mode() == "lexical":
        return None
    model = Settings.config_value("EMBED_API_MODEL")
    base_url = Settings.config_value("EMBED_API_BASE_URL") or Settings.config_value("PARSER_AI_BASE_URL")
    api_key = Settings.config_value("EMBED_API_KEY") or Settings.config_value("PARSER_AI_API_KEY")
    if not model or not base_url or not api_key:
        return None
    return OpenAI(base_url=base_url, api_key=api_key, timeout=timeout, max_retries=max_retries)


def documents_state_hash(snapshot: TaxonomySnapshot) -> str:
    """Identify the complete ordered document/hash corpus for status and persistence."""
    return canonical_hash([
        {"id": document.id, "content_hash": document.content_hash}
        for document in build_taxonomy_documents(snapshot)
    ])


def _index_snapshot_impl(
    session: Session,
    snapshot: TaxonomySnapshot,
    *,
    client=None,
    embedding_model: str | None = None,
    resolve_client: bool = True,
) -> dict:
    model = embedding_model or model_name()
    try:
        client = client if client is not None or not resolve_client else embedding_client()
        if client is None:
            return {"ok": True, "mode": "lexical", "indexed": 0}
        documents = build_taxonomy_documents(snapshot)
        state_hash = documents_state_hash(snapshot)
        if (
            semantic_index.index_state(session, model) == state_hash
            and semantic_index.count_embeddings(session, model) == len(documents)
        ):
            return {"ok": True, "mode": "semantic", "model": model, "indexed": len(documents)}
        existing = {
            record.document_id: record
            for record in semantic_index.all_embeddings(session, model)
        }
        pending = [
            document
            for document in documents
            if (record := existing.get(document.id)) is None or record.content_hash != document.content_hash
        ]
        index = 0
        while index < len(pending):
            batch = []
            batch_chars = 0
            while index < len(pending) and len(batch) < 32:
                document = pending[index]
                if batch and batch_chars + len(document.text) > 100_000:
                    break
                batch.append(document)
                batch_chars += len(document.text)
                index += 1
            vectors = encode_many(client, [document.text for document in batch], model)
            if len(vectors) != len(batch):
                raise ValueError("embedding_provider_batch_size_mismatch")
            for document, vector in zip(batch, vectors, strict=True):
                semantic_index.upsert_embedding(session, document, model, vector)
        semantic_index.delete_missing_documents(session, model, {document.id for document in documents})
        semantic_index.set_index_state(session, model, state_hash)
        session.flush()
        return {"ok": True, "mode": "semantic", "model": model, "indexed": len(documents)}
    except Exception as error:
        return {
            "ok": False,
            "mode": "lexical_fallback",
            "model": model,
            "error": provider_error_diagnosis(error),
            "indexed": 0,
        }


def index_snapshot(
    session: Session,
    snapshot: TaxonomySnapshot,
    *,
    client=None,
    embedding_model: str | None = None,
    resolve_client: bool = True,
) -> dict:
    """Encode every document in the selected snapshot inside the caller's transaction."""
    with INDEX_LOCK:
        return _index_snapshot_impl(
            session,
            snapshot,
            client=client,
            embedding_model=embedding_model,
            resolve_client=resolve_client,
        )
