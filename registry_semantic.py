import math
import os
import re

from openai import OpenAI
from sqlalchemy import select

import registry_storage
from registry_schemas import RegistrySnapshot, canonical_hash


def model_name() -> str:
    return os.getenv("EMBED_API_MODEL", "lexical")


def embedding_client():
    if os.getenv("PARSER_SEMANTIC_MODE", "auto") == "lexical":
        return None
    model = os.getenv("EMBED_API_MODEL")
    base_url = (
        os.getenv("EMBED_API_BASE_URL")
        or os.getenv("EMBED_API_BASE_UR")
        or os.getenv("PARSER_AI_BASE_URL")
    )
    api_key = os.getenv("EMBED_API_KEY") or os.getenv("PARSER_AI_API_KEY")
    if not model or not base_url or not api_key:
        return None
    return OpenAI(base_url=base_url, api_key=api_key, timeout=30.0, max_retries=2)


def encode(client, text: str) -> list[float]:
    response = client.embeddings.create(model=model_name(), input=text)
    vector = list(response.data[0].embedding)
    norm = math.sqrt(sum(value * value for value in vector))
    if not norm:
        raise ValueError("embedding_provider_returned_zero_vector")
    return [value / norm for value in vector]


def documents(snapshot: RegistrySnapshot) -> list[dict]:
    result = []
    for parser in snapshot.parsers:
        text = "\n".join([
            f"Parser: {parser.parser_id}",
            f"Family: {parser.family}: {snapshot.family_descriptions.get(parser.family, '')}",
            f"Description: {parser.description}",
            f"Fields: {', '.join(field.name + ': ' + field.description for field in parser.record_schema)}",
            f"Applicability: {', '.join(condition.field for condition in parser.applicability)}",
            f"Stages: {', '.join(stage.composite or stage.codec or stage.kind for stage in parser.stages)}",
            f"Layers: {', '.join(layer.composite or layer.codec or layer.kind for layer in parser.layers)}",
        ])
        result.append({"kind": "parser", "id": parser.parser_id, "text": text})
    for literal in snapshot.literals:
        result.append({
            "kind": "literal",
            "id": literal.name,
            "text": f"Literal: {literal.name}\nDescription: {literal.description}\nValues: {literal.values}\nNegative: {literal.negative_examples}",
        })
    for atom in snapshot.atoms:
        result.append({
            "kind": "atom",
            "id": atom.name,
            "text": f"Atom: {atom.name}\nDescription: {atom.description}\nPattern: {atom.pattern}\nPositive: {atom.positive_examples}\nNegative: {atom.negative_examples}",
        })
    for composite in snapshot.composites:
        result.append({
            "kind": "composite",
            "id": composite.name,
            "text": f"Composite: {composite.name}\nDescription: {composite.description}\nPattern: {composite.pattern}\nDependencies: {sorted(composite.dependencies)}\nPositive: {composite.positive_examples}\nNegative: {composite.negative_examples}",
        })
    return [{**item, "content_hash": canonical_hash(item["text"])} for item in result]


def index_snapshot(session, snapshot: RegistrySnapshot) -> dict:
    client = embedding_client()
    if client is None:
        return {"mode": "lexical", "indexed": 0}
    try:
        for document in documents(snapshot):
            existing = session.scalar(select(registry_storage.SemanticEmbeddingRecord).where(
                registry_storage.SemanticEmbeddingRecord.entity_kind == document["kind"],
                registry_storage.SemanticEmbeddingRecord.entity_id == document["id"],
                registry_storage.SemanticEmbeddingRecord.model_name == model_name(),
            ))
            if existing is not None and existing.content_hash == document["content_hash"]:
                continue
            vector = encode(client, document["text"])
            if existing is not None:
                existing.content_hash = document["content_hash"]
                existing.vector = vector
            else:
                session.add(registry_storage.SemanticEmbeddingRecord(
                    entity_kind=document["kind"],
                    entity_id=document["id"],
                    content_hash=document["content_hash"],
                    model_name=model_name(),
                    vector=vector,
                ))
        return {"mode": "semantic", "model": model_name(), "indexed": len(documents(snapshot))}
    except Exception as error:
        return {"mode": "lexical_fallback", "error": type(error).__name__, "indexed": 0}


def lexical_score(query: str, text: str, name: str) -> float:
    tokens = set(re.findall(r"[A-Za-z0-9_]+", query.lower()))
    if not tokens:
        return 0.0
    text_tokens = set(re.findall(r"[A-Za-z0-9_]+", text.lower()))
    overlap = len(tokens.intersection(text_tokens)) / len(tokens)
    name_hits = sum(token in name.lower() for token in tokens) / len(tokens)
    return round(min(1.0, overlap + 0.15 * name_hits), 6)


def search(snapshot: RegistrySnapshot, query: str, limit: int = 5) -> dict:
    items = documents(snapshot)
    scores = {
        (document["kind"], document["id"]): lexical_score(query, document["text"], document["id"])
        for document in items
    }
    mode = "lexical"
    client = embedding_client()
    if client is not None:
        try:
            query_vector = encode(client, query)
            with registry_storage.Session(registry_storage.engine()) as session:
                index_snapshot(session, snapshot)
                session.commit()
                records = session.scalars(select(registry_storage.SemanticEmbeddingRecord)).all()
            for record in records:
                key = (record.entity_kind, record.entity_id)
                if key in scores:
                    scores[key] = round(sum(
                        left * right for left, right in zip(query_vector, record.vector)
                    ), 6)
            mode = "semantic"
        except Exception as error:
            mode = f"lexical_fallback:{type(error).__name__}"
    matches = sorted(
        ({
            "kind": document["kind"],
            "id": document["id"],
            "score": scores[(document["kind"], document["id"])],
        } for document in items),
        key=lambda item: (-item["score"], item["kind"], item["id"]),
    )
    return {"mode": mode, "model": model_name(), "candidates": matches[:limit]}
