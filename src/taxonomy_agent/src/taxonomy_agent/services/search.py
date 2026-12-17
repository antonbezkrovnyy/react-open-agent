"""In-memory ordinary and semantic search over the complete taxonomy registry."""

import threading
from importlib.resources import files
from typing import Literal, cast

from agent_core.embedding import encode, encode_many, lexical_score
from taxonomy_agent.domain.models.search import TaxonomyDocument
from taxonomy_agent.domain.models.taxonomy import TaxonomyCategory, TaxonomyField, TaxonomySnapshot, TaxonomyValue
from taxonomy_agent.engine.taxonomy import build_taxonomy_documents


SearchMode = Literal["exact", "semantic", "hybrid"]
SemanticMode = Literal["auto", "semantic", "lexical"]


def _exact_score(query: str, document: TaxonomyDocument) -> float:
    lowered = query.lower()
    name = document.name.lower()
    if lowered == name or lowered == document.id.lower():
        return 1.0
    if lowered in name:
        return 0.95
    if lowered in document.description.lower() or lowered in document.text.lower():
        return 0.75
    return lexical_score(query, document.text, document.name)


class TaxonomySearchService:
    """A deterministic 666-document MP SIEM index with optional injected embeddings."""

    def __init__(
        self,
        snapshot: TaxonomySnapshot,
        *,
        embedding_client: object | None = None,
        embedding_model: str = "lexical",
        semantic_mode: SemanticMode = "auto",
        preloaded_vectors: dict[str, list[float]] | None = None,
        index_error: str = "",
    ) -> None:
        self.snapshot = snapshot
        self.documents = build_taxonomy_documents(snapshot)
        self.embedding_client = embedding_client
        self.embedding_model = embedding_model
        self.semantic_mode = semantic_mode
        self._vectors: dict[str, list[float]] = dict(preloaded_vectors or {})
        self._preloaded = preloaded_vectors is not None
        self._index_error = index_error
        self._lock = threading.RLock()

    def _semantic_search_data(
        self,
        query: str,
    ) -> tuple[str, list[float] | None, dict[str, list[float]]]:
        if self.semantic_mode == "lexical":
            return "lexical", None, {}
        if self._index_error:
            return f"lexical_fallback:{self._index_error}", None, {}
        if self.embedding_client is None:
            if self.semantic_mode == "semantic":
                return "lexical_fallback:embedding_client_unavailable", None, {}
            return "lexical", None, {}
        try:
            query_vector = encode(self.embedding_client, query, self.embedding_model)
            with self._lock:
                if not self._vectors and not self._preloaded:
                    vectors: dict[str, list[float]] = {}
                    for start in range(0, len(self.documents), 64):
                        batch = self.documents[start:start + 64]
                        encoded = encode_many(
                            self.embedding_client,
                            [document.text for document in batch],
                            self.embedding_model,
                        )
                        if len(encoded) != len(batch):
                            raise ValueError("embedding_provider_batch_size_mismatch")
                        vectors.update({document.id: vector for document, vector in zip(batch, encoded, strict=True)})
                    self._vectors = vectors
            if any(len(vector) != len(query_vector) for vector in self._vectors.values()):
                raise ValueError("embedding_provider_dimension_mismatch")
            return "semantic", query_vector, self._vectors
        except Exception as error:
            return f"lexical_fallback:{type(error).__name__}", None, {}

    def search_taxonomy(
        self,
        query: str,
        kind: str = "",
        mode: SearchMode = "hybrid",
        limit: int = 12,
    ) -> dict[str, object]:
        """Search all kinds by default, with explicit semantic degradation reporting."""
        if kind not in {"", "field", "value", "category"}:
            return {"ok": False, "error": f"invalid_taxonomy_kind:{kind}", "kind": kind}
        if mode not in {"exact", "semantic", "hybrid"}:
            return {"ok": False, "error": "invalid_search_mode", "mode": mode}
        if type(limit) is not int or not 1 <= limit <= 1000:
            return {"ok": False, "error": f"invalid_search_limit:{limit}", "limit": limit}
        query = query.strip()
        documents = [document for document in self.documents if not kind or document.kind == kind]
        provider_mode = "lexical"
        query_vector: list[float] | None = None
        vectors: dict[str, list[float]] = {}
        if query and mode in {"semantic", "hybrid"}:
            provider_mode, query_vector, vectors = self._semantic_search_data(query)
        items: list[dict[str, object]] = []
        for document in documents:
            exact = _exact_score(query, document) if query else 0.0
            semantic_score: float | None = None
            if query_vector is not None:
                vector = vectors.get(document.id)
                if vector is not None:
                    semantic_score = round(sum(left * right for left, right in zip(query_vector, vector, strict=True)), 6)
            if mode == "exact":
                score = exact
            elif mode == "semantic":
                score = semantic_score if semantic_score is not None else lexical_score(query, document.text, document.name)
            else:
                score = max(exact, semantic_score if semantic_score is not None else float("-inf"))
            if query and score <= 0:
                continue
            items.append({
                **document.model_dump(mode="json"),
                "score": round(score, 6),
                "exact_score": round(exact, 6),
                "semantic_score": semantic_score,
            })
        items.sort(key=lambda item: (-cast(float, item["score"]), cast(str, item["id"])))
        return {
            "ok": True,
            "mode": mode if query else "list",
            "provider_mode": provider_mode,
            "model": self.embedding_model,
            "indexed": len(self.documents),
            "items": items[:limit],
        }

    def get_taxonomy_field(self, name: str) -> TaxonomyField | None:
        """Return any field by exact name, including optional and automatic fields."""
        return next((field for field in self.snapshot.fields if field.name == name), None)

    def get_taxonomy_values(self, field: str = "") -> list[TaxonomyValue]:
        """Return all Enum values or only values of one exact field."""
        return sorted(
            (item for item in self.snapshot.values if not field or item.field == field),
            key=lambda item: (item.field, item.value),
        )

    def get_taxonomy_categories(
        self,
        generic: str = "",
        high: str = "",
        low: str = "",
    ) -> list[TaxonomyCategory]:
        """Filter hierarchy rows by exact nonempty levels; empty arguments are wildcards."""
        return sorted(
            (
                item for item in self.snapshot.categories
                if (not generic or item.generic == generic)
                and (not high or item.high == high)
                and (not low or item.low == low)
            ),
            key=lambda item: (item.generic, item.high, item.low),
        )

    def get_mapping_guidelines(self) -> str:
        """Return the complete bundled MP SIEM mapping sequence."""
        return files("taxonomy_agent.reference").joinpath("mapping_guidelines.md").read_text(encoding="utf-8")
