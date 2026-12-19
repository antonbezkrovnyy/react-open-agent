"""Optional injected-provider semantic indexing for the local MP reference."""

import hashlib
import math
import re
from typing import Any, Protocol


class EmbeddingClient(Protocol):
    """Minimal OpenAI-compatible embeddings boundary; concrete clients live in agents."""

    embeddings: Any


def normalize_vector(vector: list[float]) -> list[float]:
    if not vector or not all(math.isfinite(value) for value in vector):
        raise ValueError("embedding_provider_invalid_vector")
    norm = math.sqrt(sum(value * value for value in vector))
    if not norm or not math.isfinite(norm):
        raise ValueError("embedding_provider_returned_zero_vector")
    return [value / norm for value in vector]


def error_detail(error: Exception) -> str:
    """Keep stable provider diagnostics without leaking free-form response text."""
    message = str(error).strip()
    if re.fullmatch(r"[A-Za-z0-9_:.-]{1,80}", message):
        return f"{type(error).__name__}:{message}"
    return type(error).__name__


def cosine(left: list[float], right: list[float]) -> float:
    return round(sum(a * b for a, b in zip(left, right, strict=True)), 6)


class SemanticIndex:
    """Build one model-scoped in-memory index and reuse it for every query."""

    def __init__(self, client: EmbeddingClient, model: str) -> None:
        self._client = client
        self._model = model
        self._vectors: dict[str, list[float]] = {}
        self._content_hashes: dict[str, str] = {}
        self._dimension: int | None = None
        self._complete = False

    @property
    def complete(self) -> bool:
        return self._complete

    def _encode(self, texts: list[str]) -> list[list[float]]:
        response = self._client.embeddings.create(model=self._model, input=texts)
        if len(response.data) != len(texts):
            raise ValueError("embedding_provider_count_mismatch")
        vectors = [normalize_vector(list(item.embedding)) for item in response.data]
        if len({len(vector) for vector in vectors}) > 1:
            raise ValueError("embedding_provider_dimension_mismatch")
        if vectors and self._dimension is not None and len(vectors[0]) != self._dimension:
            raise ValueError("embedding_provider_dimension_mismatch")
        return vectors

    def ensure_complete(self, documents: dict[str, str]) -> None:
        identities = {
            document_id: hashlib.sha256(text.encode("utf-8")).hexdigest()
            for document_id, text in documents.items()
        }
        if identities == self._content_hashes and self._vectors:
            self._complete = True
            return
        self._complete = False
        pending = [
            (document_id, text)
            for document_id, text in documents.items()
            if self._content_hashes.get(document_id) != identities[document_id]
        ]
        for start in range(0, len(pending), 64):
            batch = pending[start:start + 64]
            vectors = self._encode([text for _, text in batch])
            if vectors and self._dimension is None:
                self._dimension = len(vectors[0])
            for (document_id, _), vector in zip(batch, vectors, strict=True):
                self._vectors[document_id] = vector
        stale = set(self._vectors).difference(identities)
        for document_id in stale:
            self._vectors.pop(document_id, None)
        self._content_hashes = identities
        self._complete = True

    def query(self, text: str) -> list[float]:
        return self._encode([text])[0]

    def score(self, query_vector: list[float], document_id: str) -> float:
        return cosine(query_vector, self._vectors[document_id])
