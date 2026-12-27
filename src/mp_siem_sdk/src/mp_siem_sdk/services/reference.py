"""Bounded, tokenized lexical search and pagination over the official developer reference."""

from collections import Counter, OrderedDict
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
from types import MappingProxyType
import threading
from typing import Mapping

from mp_siem_sdk.services.semantic import EmbeddingClient, SemanticIndex, error_detail

_TOKEN = re.compile(r"[^\W_]+(?:_[^\W_]+)*", re.UNICODE)
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class _ReferenceError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class _DocumentMeta:
    id: str
    title: str
    url: str
    page: str
    section_path: tuple[str, ...]
    content_sha256: str
    content_bytes: int
    ok: bool


@dataclass(frozen=True)
class _Manifest:
    documents: tuple[_DocumentMeta, ...]
    by_id: Mapping[str, _DocumentMeta]
    by_page: Mapping[str, _DocumentMeta]


@dataclass(frozen=True)
class _DocumentContent:
    text: str
    tokens: tuple[str, ...]
    token_spans: tuple[tuple[int, int, str], ...]
    frequency: Mapping[str, int]


def _tokens_with_spans(text: str) -> tuple[tuple[int, int, str], ...]:
    return tuple((match.start(), match.end(), match.group().casefold()) for match in _TOKEN.finditer(text))


def _tokens(text: str) -> tuple[str, ...]:
    return tuple(token for _, _, token in _tokens_with_spans(text))


class MpReferenceSearch:
    """Search local pages with lexical ranking and optional injected-provider hybrid semantics."""

    def __init__(
        self,
        docs_root: str | Path | None = None,
        *,
        document_cache_entries: int = 128,
        max_document_bytes: int = 8_000_000,
        embedding_client: EmbeddingClient | None = None,
        embedding_model: str = "",
    ) -> None:
        if document_cache_entries < 0 or max_document_bytes < 1:
            raise ValueError("mp_reference_config_invalid")
        self._root = Path(docs_root or os.getenv("MP_SIEM_DOCS_DIR", "docs/mp_siem_28.0")).resolve()
        self._document_cache_entries = document_cache_entries
        self._max_document_bytes = max_document_bytes
        self._semantic = (
            SemanticIndex(
                embedding_client,
                embedding_model,
                persistence_path=os.getenv("MP_SIEM_EMBEDDINGS_PATH") or None,
            )
            if embedding_client is not None and embedding_model
            else None
        )
        self._manifest_identity: tuple[int, int] | None = None
        self._manifest: _Manifest | None = None
        self._documents: OrderedDict[tuple[object, ...], _DocumentContent] = OrderedDict()
        self._cache_lock = threading.RLock()

    def search(
        self,
        query: str,
        *,
        limit: int = 8,
        snippet_chars: int = 500,
        offset: int = 0,
    ) -> dict:
        """Return ranked lexical/hybrid matches with bounded, correctly offset source snippets."""
        if not query.strip():
            return {"ok": False, "error": "mp_reference_query_empty", "items": []}
        if offset < 0:
            return {"ok": False, "error": "mp_reference_invalid_offset", "items": []}
        limit = max(1, min(limit, 20))
        snippet_chars = max(100, min(snippet_chars, 2000))
        try:
            manifest = self._load_manifest()
        except _ReferenceError as error:
            return {"ok": False, "error": error.code, "items": []}
        terms = list(dict.fromkeys(_tokens(query.casefold())))
        if not terms:
            return {"ok": False, "error": "mp_reference_query_empty", "items": []}
        candidates: list[dict] = []
        warnings: list[str] = []
        for document in manifest.documents:
            if not document.ok:
                continue
            try:
                loaded = self._load_document(document)
            except _ReferenceError as error:
                warnings.append(f"{document.id}:{error.code}")
                continue
            title_spans = _tokens_with_spans(document.title)
            title_tokens = tuple(token for _, _, token in title_spans)
            title_frequency = Counter(title_tokens)
            section_tokens = tuple(token for section in document.section_path for token in _tokens(section))
            section_frequency = Counter(section_tokens)
            coverage = sum(
                term in loaded.frequency or term in title_frequency or term in section_frequency
                for term in terms
            )
            if not coverage and self._semantic is None:
                continue
            frequency = sum(
                loaded.frequency.get(term, 0) + title_frequency.get(term, 0) + section_frequency.get(term, 0)
                for term in terms
            )
            title_hits = sum(title_frequency.get(term, 0) for term in terms)
            section_hits = sum(section_frequency.get(term, 0) for term in terms)
            normalized_query = " ".join(terms)
            exact_title = " ".join(title_tokens) == normalized_query
            exact_section = any(" ".join(_tokens(section)) == normalized_query for section in document.section_path)
            score = (
                frequency
                + 10 * title_hits
                + 5 * section_hits
                + (1000 if exact_title else 0)
                + (200 if exact_section else 0)
            )
            first = min(
                (start for start, _, token in loaded.token_spans if token in terms),
                default=0,
            )
            snippet_start, snippet_end = self._snippet_bounds(first, len(loaded.text), snippet_chars)
            snippet = " ".join(loaded.text[snippet_start:snippet_end].split())
            candidates.append({
                "id": document.id,
                "title": document.title,
                "url": document.url,
                "page": document.page,
                "section_path": list(document.section_path),
                "snippet": snippet,
                "snippet_start": snippet_start,
                "snippet_end": snippet_end,
                "snippet_chars": snippet_chars,
                "snippet_truncated": snippet_start > 0 or snippet_end < len(loaded.text),
                "score": score,
                "_coverage": coverage,
                "_title_hits": title_hits,
                "_section_hits": section_hits,
                "_exact_title": exact_title,
                "_exact_section": exact_section,
            })
        provider_mode = "lexical"
        query_vector: list[float] | None = None
        semantic = self._semantic
        if semantic is not None:
            try:
                semantic.ensure_complete({
                    document.id: (self._load_document(document).text)
                    for document in manifest.documents
                    if document.ok
                })
                query_vector = semantic.query(query)
                for item in candidates:
                    item["_semantic_score"] = semantic.score(query_vector, item["id"])
                provider_mode = "hybrid"
            except Exception as error:
                query_vector = None
                # Semantic-only candidates have no fallback evidence. Never turn
                # a provider outage into an unfiltered full-corpus response.
                candidates = [item for item in candidates if item["_coverage"] > 0]
                for item in candidates:
                    item.pop("_semantic_score", None)
                provider_mode = f"lexical_fallback:{error_detail(error)}"
                warnings.append(provider_mode)
        exact = [item for item in candidates if item["_coverage"] == len(terms)]
        match_mode = "and" if exact or len(terms) == 1 else "or_fallback"
        matches = exact or candidates
        matches.sort(
            key=lambda item: (
                -item.get("_semantic_score", 0.0),
                -item["_coverage"],
                -item["_exact_title"],
                -item["_exact_section"],
                -item["_title_hits"],
                -item["_section_hits"],
                -item["score"],
                item["id"],
            )
        )
        page = matches[offset:offset + limit]
        items = []
        for item in page:
            public = {key: value for key, value in item.items() if not key.startswith("_")}
            if "_semantic_score" in item:
                public["semantic_score"] = item["_semantic_score"]
            items.append(public)
        next_offset = offset + len(items) if offset + len(items) < len(matches) else None
        result = {
            "ok": True,
            "query": query,
            "provider_mode": provider_mode,
            "match_mode": match_mode if matches else "none",
            "items": items,
            "total": len(matches),
            "offset": offset,
            "limit": limit,
            "next_offset": next_offset,
            "has_more": next_offset is not None,
        }
        if warnings:
            result["warnings"] = _unique(warnings)
        return result

    def get_page(self, page: str, *, offset: int = 0, limit_chars: int = 6000) -> dict:
        """Return one document by id/path with exact Unicode offsets and pagination metadata."""
        if offset < 0:
            return {"ok": False, "error": "mp_reference_invalid_offset"}
        limit_chars = max(100, min(limit_chars, 50_000))
        try:
            manifest = self._load_manifest()
            document = manifest.by_id.get(page) or manifest.by_page.get(page)
            if document is None or not document.ok:
                raise _ReferenceError("mp_reference_page_not_found")
            loaded = self._load_document(document)
        except _ReferenceError as error:
            return {"ok": False, "error": error.code}
        total = len(loaded.text)
        start = min(offset, total)
        end = min(start + limit_chars, total)
        next_offset = end if end < total else None
        previous_offset = max(0, start - limit_chars) if start > 0 else None
        return {
            "ok": True,
            "id": document.id,
            "title": document.title,
            "url": document.url,
            "page": document.page,
            "section_path": list(document.section_path),
            "content": loaded.text[start:end],
            "offset": start,
            "requested_offset": offset,
            "limit_chars": limit_chars,
            "returned_chars": end - start,
            "total_chars": total,
            "previous_offset": previous_offset,
            "next_offset": next_offset,
            "has_more": next_offset is not None,
            "truncated": start > 0 or next_offset is not None,
            "provider_mode": "lexical",
        }

    @staticmethod
    def _snippet_bounds(match_start: int, total_chars: int, snippet_chars: int) -> tuple[int, int]:
        context = min(100, snippet_chars // 4)
        start = max(0, match_start - context)
        end = min(total_chars, start + snippet_chars)
        start = max(0, end - snippet_chars)
        return start, end

    def _load_manifest(self) -> _Manifest:
        path = self._root / "manifest.json"
        try:
            stat = path.stat()
        except OSError as error:
            raise _ReferenceError("mp_reference_unavailable") from error
        identity = (stat.st_mtime_ns, stat.st_size)
        with self._cache_lock:
            if self._manifest is not None and self._manifest_identity == identity:
                return self._manifest
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            rows = data["documents"]
            if not isinstance(rows, list):
                raise TypeError
            documents = tuple(self._document_meta(row) for row in rows)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            raise _ReferenceError("mp_reference_invalid_manifest") from error
        by_id = {document.id: document for document in documents}
        by_page = {document.page: document for document in documents}
        if len(by_id) != len(documents) or len(by_page) != len(documents):
            raise _ReferenceError("mp_reference_invalid_manifest")
        manifest = _Manifest(
            documents=documents,
            by_id=MappingProxyType(by_id),
            by_page=MappingProxyType(by_page),
        )
        with self._cache_lock:
            self._manifest = manifest
            self._manifest_identity = identity
            self._documents.clear()
        return manifest

    @staticmethod
    def _document_meta(row: object) -> _DocumentMeta:
        if not isinstance(row, dict):
            raise TypeError
        section = row["section_path"]
        if not isinstance(section, list) or not all(isinstance(item, str) for item in section):
            raise TypeError
        values = [row[name] for name in ("id", "title", "url", "markdown", "content_sha256")]
        if not all(isinstance(value, str) for value in values) or not isinstance(row["content_bytes"], int):
            raise TypeError
        return _DocumentMeta(
            id=row["id"],
            title=row["title"],
            url=row["url"],
            page=row["markdown"],
            section_path=tuple(section),
            content_sha256=row["content_sha256"],
            content_bytes=row["content_bytes"],
            ok=row.get("ok") is True,
        )

    def _load_document(self, document: _DocumentMeta) -> _DocumentContent:
        path = self._safe_page_path(document.page)
        try:
            stat = path.stat()
        except OSError as error:
            raise _ReferenceError("mp_reference_document_unavailable") from error
        key = (document.page, document.content_sha256, stat.st_mtime_ns, stat.st_size)
        with self._cache_lock:
            cached = self._documents.get(key)
            if cached is not None:
                self._documents.move_to_end(key)
                return cached
        try:
            with path.open("rb") as stream:
                raw = stream.read(self._max_document_bytes + 1)
            if len(raw) > self._max_document_bytes:
                raise _ReferenceError("mp_reference_document_too_large")
            # Official archives may hash the source API document rather than mirrored Markdown.
            # Verify only when the declared byte count identifies the local representation.
            if _SHA256.fullmatch(document.content_sha256) and document.content_bytes == len(raw):
                actual = hashlib.sha256(raw).hexdigest()
                if actual != document.content_sha256:
                    raise _ReferenceError("mp_reference_document_changed")
            text = raw.decode("utf-8")
        except _ReferenceError:
            raise
        except (OSError, UnicodeDecodeError) as error:
            raise _ReferenceError("mp_reference_document_invalid") from error
        spans = _tokens_with_spans(text)
        frequency = Counter(token for _, _, token in spans)
        loaded = _DocumentContent(
            text=text,
            tokens=tuple(token for _, _, token in spans),
            token_spans=spans,
            frequency=MappingProxyType(dict(frequency)),
        )
        if self._document_cache_entries:
            with self._cache_lock:
                self._documents[key] = loaded
                self._documents.move_to_end(key)
                while len(self._documents) > self._document_cache_entries:
                    self._documents.popitem(last=False)
        return loaded

    def _safe_page_path(self, relative: str) -> Path:
        try:
            path = (self._root / relative).resolve()
            path.relative_to(self._root)
        except (OSError, ValueError) as error:
            raise _ReferenceError("mp_reference_invalid_page") from error
        return path


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))
