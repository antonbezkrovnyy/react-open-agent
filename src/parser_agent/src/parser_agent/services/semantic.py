import json
import re
from typing import Protocol

from openai import OpenAI

# Механизмы переехали в agent_core.embedding (2026-12, seam closed); normalize_vector —
# ре-экспорт для тестов-пинов, конфиг и сетевой клиент остаются здесь.
from agent_core.embedding import (
    encode as _core_encode,
    encode_many as _core_encode_many,
    lexical_score,
    normalize_vector,  # noqa: F401 — ре-экспорт (tests/test_error_codes.py)
)
from parser_agent.config import Settings
from parser_agent.domain.models import RegistrySnapshot, SourceRef
from parser_agent.domain.models.primitives import canonical_hash
from parser_agent.storage import localization as localization_storage
from parser_agent.storage import semantic_index as registry_storage


class EmbeddingProvider(Protocol):
    def encode(self, text: str) -> list[float]: ...
    def encode_many(self, texts: list[str]) -> list[list[float]]: ...


class LexicalFallback:
    def score(self, query: str, text: str, name: str) -> float:
        return lexical_score(query, text, name)


def model_name() -> str:
    return Settings.from_env(require_database=False).embedding_model or "lexical"


def embedding_client(timeout: float | None = None, max_retries: int | None = None):
    settings = Settings.from_env(require_database=False)
    if settings.semantic_mode == "lexical":
        return None
    model = settings.embedding_model
    base_url = settings.embedding_base_url or settings.ai_base_url
    api_key = settings.embedding_api_key or settings.ai_api_key
    if not model or not base_url or not api_key:
        return None
    return OpenAI(
        base_url=base_url,
        api_key=api_key,
        timeout=timeout or settings.embedding_timeout_seconds,
        max_retries=settings.embedding_max_retries if max_retries is None else max_retries,
    )


def encode(client, text: str) -> list[float]:
    return _core_encode(client, text, model_name())


def encode_many(client, texts: list[str]) -> list[list[float]]:
    return _core_encode_many(client, texts, model_name())


def encode_batch(client, batch: list[dict]) -> list[list[float]]:
    """Эмбеддинги пачки документов; поставщик обязан вернуть вектор на каждый документ."""
    vectors = encode_many(client, [document["text"] for document in batch])
    if len(vectors) != len(batch):
        raise ValueError("embedding_provider_batch_size_mismatch")
    return vectors


def documents(snapshot: RegistrySnapshot, research_records=None, english_texts=None) -> list[dict]:
    english_texts = english_texts or {}

    def english(kind: str, identifier: str, field_name: str, current: str) -> str:
        return english_texts.get((kind, identifier, field_name), current)

    result = []
    for family, description in snapshot.family_descriptions.items():
        parser_ids = [parser.parser_id for parser in snapshot.parsers if parser.family == family]
        result.append({
            "kind": "family",
            "id": family,
            "text": f"Family: {family}\nDescription: {english('family', family, 'description', description)}\nParsers: {', '.join(parser_ids)}",
        })
    for parser in snapshot.parsers:
        text = "\n".join([
            f"Parser: {parser.parser_id}",
            f"Family: {parser.family}: {snapshot.family_descriptions.get(parser.family, '')}",
            f"Description: {english('parser', parser.parser_id, 'description', parser.description)}",
            f"Fields: {', '.join(field.name + ': ' + field.description for field in parser.record_schema)}",
            f"Applicability: {', '.join(condition.field for condition in parser.applicability)}",
            f"Layers: {', '.join(layer.composite or layer.codec or layer.kind for layer in parser.layers)}",
        ])
        result.append({"kind": "parser", "id": parser.parser_id, "text": text})
        for field in parser.record_schema:
            result.append({
                "kind": "field",
                "id": f"{parser.parser_id}:field:{field.name}",
                "text": "\n".join([
                    f"Field: {field.name}",
                    f"Parser: {parser.parser_id}; Family: {parser.family}",
                    f"Description: {english('field', f'{parser.parser_id}:{field.name}', 'description', field.description)}",
                    f"Source: {field.source}; Type: {field.type}",
                    f"Required: {field.required}; Category: {field.category}",
                ]),
            })
        for layer in parser.layers:
            source = layer.source.model_dump(mode="json") if isinstance(layer.source, SourceRef) else layer.source
            result.append({
                "kind": "layer",
                "id": f"{parser.parser_id}:{layer.id}",
                "text": "\n".join([
                    f"Layer: {layer.id}",
                    f"Parser: {parser.parser_id}",
                    f"Kind: {layer.kind}; Mode: {layer.mode}",
                    f"Source: {source}",
                    f"Composite: {layer.composite or ''}; Codec: {layer.codec or ''}",
                ]),
            })
        for case in parser.evidence:
            result.append({
                "kind": "evidence",
                "id": f"{parser.parser_id}:evidence:positive:{canonical_hash(case.raw)}",
                "text": "\n".join([
                    "Evidence: positive",
                    f"Parser: {parser.parser_id}; Family: {parser.family}",
                    f"RAW: {case.raw}",
                    f"Expected: {case.expected}",
                ]),
            })
        for raw in parser.negative_evidence:
            result.append({
                "kind": "evidence",
                "id": f"{parser.parser_id}:evidence:negative:{canonical_hash(raw)}",
                "text": "\n".join([
                    "Evidence: negative",
                    f"Parser: {parser.parser_id}; Family: {parser.family}",
                    f"RAW: {raw}",
                    "Expected: {}",
                ]),
            })
    for literal in snapshot.literals:
        result.append({
            "kind": "literal",
            "id": literal.name,
            "text": f"Literal: {literal.name}\nDescription: {english('literal', literal.name, 'description', literal.description)}\nValues: {literal.values}\nNegative: {literal.negative_examples}",
        })
    for atom in snapshot.atoms:
        result.append({
            "kind": "atom",
            "id": atom.name,
            "text": f"Atom: {atom.name}\nDescription: {english('atom', atom.name, 'description', atom.description)}\nPattern: {atom.pattern}\nPositive: {atom.positive_examples}\nNegative: {atom.negative_examples}",
        })
    for composite in snapshot.composites:
        result.append({
            "kind": "composite",
            "id": composite.name,
            "text": f"Composite: {composite.name}\nDescription: {english('composite', composite.name, 'description', composite.description)}\nPattern: {composite.pattern}\nDependencies: {sorted(composite.dependencies)}\nPositive: {composite.positive_examples}\nNegative: {composite.negative_examples}",
        })
    for record in research_records or []:
        result.append({
            "kind": "research",
            "id": str(record.id),
            "text": "\n".join([
                f"Research: {record.id}",
                f"Response: {json.dumps(record.response, ensure_ascii=False, sort_keys=True)}",
                f"Report: {json.dumps(record.report, ensure_ascii=False, sort_keys=True)}",
            ]),
        })
    return [{**item, "content_hash": canonical_hash(item["text"])} for item in result]


def error_detail(error: Exception) -> str:
    """Имя исключения для lexical_fallback; если сообщение — код без шума, то и код."""
    message = str(error).strip()
    if re.fullmatch(r"[A-Za-z0-9_:.-]{1,80}", message):
        return f"{type(error).__name__}:{message}"
    return type(error).__name__


def preflight() -> dict:
    client = embedding_client()
    if client is None:
        if Settings.from_env(require_database=False).semantic_mode == "lexical":
            return {"ok": True, "mode": "lexical"}
        return {"ok": False, "error": "embedding_client_unavailable"}
    try:
        vector = encode(client, "Parser Registry embedding preflight")
        return {"ok": True, "mode": "semantic", "model": model_name(), "dimension": len(vector)}
    except Exception as error:
        return {"ok": False, "mode": "semantic", "model": model_name(), "error": type(error).__name__}


def index_snapshot(session, snapshot: RegistrySnapshot, client=None) -> dict:
    client = client or embedding_client()
    if client is None:
        return {"ok": True, "mode": "lexical", "indexed": 0}
    try:
        research_records = registry_storage.research_records(session)
        items = documents(snapshot, research_records, localization_storage.english_texts(session))
        state_hash = canonical_hash([
            {"kind": item["kind"], "id": item["id"], "content_hash": item["content_hash"]}
            for item in items
        ])
        if registry_storage.index_state(session, model_name()) == state_hash:
            return {"ok": True, "mode": "semantic", "model": model_name(), "indexed": len(items)}
        existing = {
            (record.entity_kind, record.entity_id): record
            for record in registry_storage.all_embeddings(session, model_name())
        }
        pending = [
            document
            for document in items
            if (record := existing.get((document["kind"], document["id"]))) is None
            or record.content_hash != document["content_hash"]
        ]
        batch_size = Settings.from_env(require_database=False).embedding_batch_size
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
            vectors = encode_batch(client, batch)
            for document, vector in zip(batch, vectors, strict=True):
                registry_storage.upsert_embedding(session, document, model_name(), vector)
        registry_storage.set_index_state(session, model_name(), state_hash)
        return {"ok": True, "mode": "semantic", "model": model_name(), "indexed": len(items)}
    except Exception as error:
        return {"ok": False, "mode": "lexical_fallback", "error": error_detail(error), "indexed": 0}





def search_many(snapshot: RegistrySnapshot, query: str, requests: list[dict], timeout: float | None = None) -> dict:
    timeout = timeout or Settings.from_env(require_database=False).embedding_search_timeout_seconds
    with registry_storage.Session(registry_storage.engine()) as session:
        research_records = registry_storage.research_records(session)
        all_documents = documents(snapshot, research_records, localization_storage.english_texts(session))
        lexical = LexicalFallback()
        mode = "lexical"
        query_vector = None
        vectors = {}
        client = embedding_client(timeout=timeout, max_retries=0)
        if client is not None:
            try:
                query_vector = encode(client, query)
                index_result = index_snapshot(session, snapshot, client=client)
                if not index_result.get("ok"):
                    session.rollback()
                    mode = f"lexical_fallback:{index_result.get('error', 'semantic_index_failed')}"
                else:
                    session.commit()
                    records = registry_storage.all_embeddings(session, model_name())
                    vectors = {(record.entity_kind, record.entity_id): record.vector for record in records}
                    mode = "semantic"
            except Exception as error:
                session.rollback()
                mode = f"lexical_fallback:{error_detail(error)}"
        if mode == "semantic" and query_vector is not None:
            if any(len(vector) != len(query_vector) for vector in vectors.values()):
                # zip() would silently truncate dimensions and invent semantic scores.
                mode = "lexical_fallback:embedding_provider_dimension_mismatch"
        results = []
        for request in requests:
            kinds = request.get("kinds")
            items = [document for document in all_documents if kinds is None or document["kind"] in kinds]
            scores = {
                (document["kind"], document["id"]): lexical.score(query, document["text"], document["id"])
                for document in items
            }
            if mode == "semantic":
                for document in items:
                    key = (document["kind"], document["id"])
                    vector = vectors.get(key)
                    if query_vector is not None and vector is not None:
                        scores[key] = round(sum(left * right for left, right in zip(query_vector, vector)), 6)
            matches = sorted(
                ({"kind": document["kind"], "id": document["id"], "score": scores[(document["kind"], document["id"])]} for document in items),
                key=lambda item: (-item["score"], item["kind"], item["id"]),
            )
            results.append({"candidates": matches[:request.get("limit", 5)]})
    return {"mode": mode, "model": model_name(), "results": results}


def search(snapshot: RegistrySnapshot, query: str, limit: int = 5, kinds: set[str] | None = None) -> dict:
    result = search_many(snapshot, query, [{"limit": limit, "kinds": kinds}])
    return {"mode": result["mode"], "model": result["model"], "candidates": result["results"][0]["candidates"]}
