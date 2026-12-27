"""Семантика нормализатора: documents/индексация/поиск сущностей и research.

Механизм эмбеддингов — общее ядро `agent_core.embedding` (шов к парсеру
закрыт в 2026-12), таблицы — через storage.semantic_index. Падение провайдера
никогда не ломает поиск: честный lexical fallback с указанием причины.
"""
import json
import threading

from openai import OpenAI
from sqlalchemy.orm import Session

from normalization_agent.config import Settings
from normalization_agent.domain.models.registry import NormalizationSnapshot
from normalization_agent.engine.normalize import expand_profile_rules
from normalization_agent.storage import semantic_index
from normalization_agent.storage.db import Session as DatabaseSession, engine, ensure_schema
from agent_core.embedding import (
    encode as _core_encode,
    encode_many as _core_encode_many,
    lexical_score,
)
from parser_agent.config import Settings as ParserSettings
from parser_agent.domain.models.primitives import canonical_hash


def model_name() -> str:
    # Ключ тот же, что у парсера (общий сетап эмбеддингов), разрешение — то же.
    return ParserSettings.from_env(require_database=False).embedding_model or "lexical"


def encode(client, text: str) -> list[float]:
    return _core_encode(client, text, model_name())


def encode_many(client, texts: list[str]) -> list[list[float]]:
    return _core_encode_many(client, texts, model_name())


MAX_EMBEDDING_DOCUMENT_CHARS = 16000
MAX_RESEARCH_RESULT_CHARS = 4000


ENTITY_COLLECTIONS = {
    "field": "normalization_fields",
    "lookup": "lookups",
    "transform": "transforms",
    "component": "normalization_components",
    "profile": "normalization_profiles",
}


def _identifier(item, kind: str) -> str:
    return item.parser_id if kind == "profile" else item.name


def _usage(snapshot: NormalizationSnapshot) -> dict[str, dict[str, list[str]]]:
    usage = {kind: {} for kind in ENTITY_COLLECTIONS}
    for profile in snapshot.normalization_profiles:
        rules, _ = expand_profile_rules(snapshot, profile)
        usage["profile"].setdefault(profile.parser_id, []).append(profile.parser_id)
        for binding in profile.components:
            usage["component"].setdefault(binding.component, []).append(profile.parser_id)
        for rule in rules:
            usage["field"].setdefault(rule.field, []).append(profile.parser_id)
            ref = rule.ref_name()
            if rule.kind == "lookup" and ref:
                usage["lookup"].setdefault(ref, []).append(profile.parser_id)
            if rule.kind == "computed" and ref:
                usage["transform"].setdefault(ref, []).append(profile.parser_id)
    return {
        kind: {name: sorted(set(parser_ids)) for name, parser_ids in items.items()}
        for kind, items in usage.items()
    }


def inspect_entity(snapshot: NormalizationSnapshot, kind: str, entity_id: str) -> dict:
    collection = ENTITY_COLLECTIONS.get(kind)
    if collection is None:
        return {"ok": False, "error": "unknown_normalization_entity_kind", "kind": kind}
    item = next((item for item in getattr(snapshot, collection) if _identifier(item, kind) == entity_id), None)
    if item is None:
        return {"ok": False, "error": "normalization_entity_not_found", "kind": kind, "id": entity_id}
    usage = _usage(snapshot)
    result = {
        "ok": True,
        "kind": kind,
        "id": entity_id,
        "entity": item.model_dump(mode="json"),
        "parser_ids": usage[kind].get(entity_id, []),
    }
    if kind == "profile":
        rules = expand_profile_rules(snapshot, item)[0]
        result["lookup_ids"] = sorted({ref for rule in rules if rule.kind == "lookup" and (ref := rule.ref_name()) is not None})
        result["transform_ids"] = sorted({ref for rule in rules if rule.kind == "computed" and (ref := rule.ref_name()) is not None})
        result["component_ids"] = [binding.component for binding in item.components]
    return result


def _english_data(value):
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            if key in {"description_en", "response_ru"}:
                continue
            result[key] = _english_data(item)
        if "description_en" in value and value["description_en"]:
            result["description"] = value["description_en"]
        return result
    if isinstance(value, list):
        return [_english_data(item) for item in value]
    return value


def documents(snapshot: NormalizationSnapshot, research_records=None) -> list[dict]:
    result = []
    for kind, collection in ENTITY_COLLECTIONS.items():
        for item in getattr(snapshot, collection):
            entity_id = _identifier(item, kind)
            inspected = inspect_entity(snapshot, kind, entity_id)
            text = json.dumps(_english_data(inspected), ensure_ascii=False, sort_keys=True)
            result.append({"kind": kind, "id": entity_id, "text": text})
    for record in research_records or []:
        response = record.response
        preview = response.get("preview", {})
        text = json.dumps(_english_data({
            "research_id": record.id,
            "parser_id": record.parser_id,
            "task": record.task,
            "status": record.status,
            "text": response.get("text", ""),
            "error": response.get("error", record.error),
            "changes": response.get("changes", []),
            "normalized": preview.get("normalized", {}),
            "errors": preview.get("errors", []),
            "validation": response.get("validation", {}),
            "draft": response.get("draft", {}),
            "publish": response.get("publish", {}),
            "model_metrics": record.model_metrics,
        }), ensure_ascii=False, sort_keys=True)
        result.append({"kind": "research", "id": str(record.id), "text": text})
    result = [{**item, "content_hash": canonical_hash(item["text"])} for item in result]
    return [{**item, "text": item["text"][:MAX_EMBEDDING_DOCUMENT_CHARS]} for item in result]


def _semantic_mode() -> str:
    """Явный NORMALIZATION_SEMANTIC_MODE важнее parser; без него — fallback PARSER_SEMANTIC_MODE."""
    own = Settings.from_env(require_database=False).semantic_mode
    if own is not None:
        return own
    return ParserSettings.from_env(require_database=False).semantic_mode


def embedding_client(timeout=None, max_retries=None):
    if _semantic_mode() == "lexical":
        return None
    provider = ParserSettings.from_env(require_database=False)
    model = provider.embedding_model
    base_url = provider.embedding_base_url
    api_key = provider.embedding_api_key or provider.ai_api_key
    if not model or not base_url or not api_key:
        return None
    return OpenAI(
        base_url=base_url,
        api_key=api_key,
        timeout=provider.embedding_timeout_seconds if timeout is None else timeout,
        max_retries=provider.embedding_max_retries if max_retries is None else max_retries,
    )


def preflight() -> dict:
    client = embedding_client()
    if client is None:
        if _semantic_mode() == "lexical":
            return {"ok": True, "mode": "lexical"}
        return {"ok": False, "error": "embedding_client_unavailable"}
    try:
        vector = encode(client, "Normalization Registry embedding preflight")
        return {"ok": True, "mode": "semantic", "model": model_name(), "dimension": len(vector)}
    except Exception as error:
        return {"ok": False, "mode": "semantic", "model": model_name(), "error": type(error).__name__}


def _index_snapshot_impl(session: Session, snapshot: NormalizationSnapshot, client=None) -> dict:
    try:
        client = client or embedding_client()
        if client is None:
            return {"ok": True, "mode": "lexical", "indexed": 0}
        items = documents(snapshot, semantic_index.research_records(session))
        state_hash = canonical_hash([
            {"kind": item["kind"], "id": item["id"], "content_hash": item["content_hash"]}
            for item in items
        ])
        if semantic_index.index_state(session, model_name()) == state_hash:
            return {"ok": True, "mode": "semantic", "model": model_name(), "indexed": len(items)}
        pending = []
        for document in items:
            existing = semantic_index.find_embedding(session, document["kind"], document["id"], model_name())
            if existing is None or existing.content_hash != document["content_hash"]:
                pending.append(document)
        batch_size = ParserSettings.from_env(require_database=False).embedding_batch_size
        index = 0
        while index < len(pending):
            batch = []
            batch_chars = 0
            while index < len(pending) and len(batch) < batch_size:
                document = pending[index]
                if batch and batch_chars + len(document["text"]) > 100_000:
                    break
                batch.append(document)
                batch_chars += len(document["text"])
                index += 1
            vectors = encode_many(client, [document["text"] for document in batch])
            if len(vectors) != len(batch):
                raise ValueError("embedding_provider_batch_size_mismatch")
            for document, vector in zip(batch, vectors, strict=True):
                semantic_index.upsert_embedding(session, document, model_name(), vector)
        semantic_index.set_index_state(session, model_name(), state_hash)
        session.flush()
        return {"ok": True, "mode": "semantic", "model": model_name(), "indexed": len(items)}
    except Exception as error:
        return {"ok": False, "mode": "lexical_fallback", "error": type(error).__name__, "detail": str(error), "indexed": 0}


INDEX_LOCK = threading.RLock()


def index_snapshot(session: Session, snapshot: NormalizationSnapshot, client=None) -> dict:
    with INDEX_LOCK:
        return _index_snapshot_impl(session, snapshot, client)


def _search_index(session: Session, snapshot: NormalizationSnapshot, query: str, provider_mode: str):
    try:
        client = embedding_client(timeout=8.0, max_retries=0)
    except Exception as error:
        return f"lexical_fallback:{type(error).__name__}", None, {}
    if client is None:
        return provider_mode, None, {}
    try:
        query_vector = encode(client, query)
        with INDEX_LOCK:
            indexed = index_snapshot(session, snapshot, client=client)
            if not indexed.get("ok"):
                session.rollback()
                return f"lexical_fallback:{indexed.get('error', 'semantic_index_failed')}", None, {}
            session.commit()
            records = [
                record for record in semantic_index.all_embeddings(session)
                if record.model_name == model_name()
            ]
            vectors = {(record.entity_kind, record.entity_id): record.vector for record in records}
        if any(len(vector) != len(query_vector) for vector in vectors.values()):
            return "lexical_fallback:embedding_provider_dimension_mismatch", None, {}
        return "semantic", query_vector, vectors
    except Exception as error:
        session.rollback()
        return f"lexical_fallback:{type(error).__name__}", None, {}


def _exact_score(query: str, text: str, name: str, aliases: list[str] | None = None) -> float:
    lowered = query.lower()
    if lowered == name.lower() or lowered in (aliases or []):
        return 1.0
    if lowered in name.lower() or any(lowered in alias.lower() for alias in aliases or []):
        return 0.95
    if lowered in text.lower():
        return 0.75
    return lexical_score(query, text, name)


def _search_result(inspected: dict, kind: str, score: float, exact: float, semantic_score: float | None) -> dict:
    entity = inspected["entity"]
    if kind == "profile":
        entity = {
            **{key: value for key, value in entity.items() if key not in {"evidence", "negative_evidence"}},
            "evidence_count": len(entity.get("evidence", [])),
            "negative_evidence_count": len(entity.get("negative_evidence", [])),
        }
    elif kind == "transform":
        entity = {
            **{key: value for key, value in entity.items() if key not in {"positive_examples", "negative_examples"}},
            "positive_example_count": len(entity.get("positive_examples", [])),
            "negative_example_count": len(entity.get("negative_examples", [])),
        }
    return {
        **entity,
        "kind": kind,
        "id": inspected["id"],
        "parser_ids": inspected["parser_ids"],
        "score": round(score, 6),
        "exact_score": round(exact, 6),
        "semantic_score": semantic_score,
    }


def search_entities(
    snapshot: NormalizationSnapshot,
    query: str,
    kind: str,
    mode: str = "hybrid",
    limit: int = 12,
) -> dict:
    if kind not in ENTITY_COLLECTIONS:
        return {"ok": False, "error": "unknown_normalization_entity_kind", "kind": kind}
    if mode not in {"exact", "semantic", "hybrid"}:
        return {"ok": False, "error": "invalid_search_mode"}
    ensure_schema()
    query = query.strip()
    with DatabaseSession(engine()) as session:
        all_documents = documents(snapshot, semantic_index.research_records(session))
        items = [document for document in all_documents if document["kind"] == kind]
        provider_mode = "lexical"
        query_vector = None
        vectors = {}
        if query and mode in {"semantic", "hybrid"}:
            provider_mode, query_vector, vectors = _search_index(session, snapshot, query, provider_mode)
        results = []
        for document in items:
            inspected = inspect_entity(snapshot, kind, document["id"])
            aliases = inspected["entity"].get("aliases", [])
            exact = _exact_score(query, document["text"], document["id"], aliases) if query else 0.0
            semantic_score = None
            if query_vector is not None:
                vector = vectors.get((kind, document["id"]))
                if vector is not None:
                    semantic_score = round(sum(left * right for left, right in zip(query_vector, vector)), 6)
            if mode == "exact":
                score = exact
            elif mode == "semantic":
                score = semantic_score if semantic_score is not None else lexical_score(query, document["text"], document["id"])
            else:
                score = max(exact, semantic_score if semantic_score is not None else float("-inf"))
            if query and score <= 0:
                continue
            results.append(_search_result(inspected, kind, score, exact, semantic_score))
        results.sort(key=lambda item: (-item["score"], item["id"]))
        return {
            "ok": True,
            "mode": mode if query else "list",
            "provider_mode": provider_mode,
            "model": model_name(),
            "items": results[:limit],
        }


def search_research(snapshot: NormalizationSnapshot, query: str, parser_id: str = "", limit: int = 12) -> dict:
    ensure_schema()
    query = query.strip()
    provider_mode = "lexical"
    query_vector = None
    vectors = {}
    with DatabaseSession(engine()) as session:
        records = [{
            "id": record.id,
            "parser_id": record.parser_id,
            "task": record.task,
            "status": record.status,
            "response": record.response,
            "draft_id": record.draft_id,
            "release": record.release,
            "model_metrics": record.model_metrics,
        } for record in semantic_index.research_records(session)]
        records.sort(key=lambda record: -record["id"])
        if query:
            provider_mode, query_vector, vectors = _search_index(session, snapshot, query, provider_mode)
    if parser_id:
        records = [record for record in records if record["parser_id"] == parser_id]
    items = []
    for record in records:
        response_text = str(record["response"].get("text", ""))
        text = f"{record['task']}\n{response_text}"
        lexical = lexical_score(query, text, str(record["id"])) if query else 0.0
        vector = vectors.get(("research", str(record["id"])))
        semantic_score = None
        if query_vector is not None and vector is not None:
            semantic_score = round(sum(left * right for left, right in zip(query_vector, vector)), 6)
        score = max(lexical, semantic_score if semantic_score is not None else float("-inf"))
        if query and score <= 0:
            continue
        items.append({
            "research_id": record["id"],
            "parser_id": record["parser_id"],
            "task": record["task"],
            "status": record["status"],
            "text": response_text[:MAX_RESEARCH_RESULT_CHARS],
            "text_truncated": len(response_text) > MAX_RESEARCH_RESULT_CHARS,
            "draft_id": record["draft_id"],
            "release": record["release"],
            "model_metrics": record["model_metrics"],
            "score": score,
            "semantic_score": semantic_score,
        })
    items.sort(key=lambda item: (-item["score"], -item["research_id"]))
    return {"ok": True, "mode": "research", "provider_mode": provider_mode, "items": items[:limit]}
