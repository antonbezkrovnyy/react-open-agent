"""Bounded lexical search over the complete downloaded official developer reference."""

import json
import os
from pathlib import Path


class MpReferenceSearch:
    """Search all locally archived MP SIEM pages without pretending semantic similarity."""

    def __init__(self, docs_root: str | Path | None = None) -> None:
        self._root = Path(docs_root or os.getenv("MP_SIEM_DOCS_DIR", "docs/mp_siem_28.0"))

    def search(self, query: str, *, limit: int = 8, snippet_chars: int = 500) -> dict:
        """Return title, source URL, local page and a bounded snippet for each match."""
        if not query.strip():
            return {"ok": False, "error": "mp_reference_query_empty", "items": []}
        limit = max(1, min(limit, 20))
        snippet_chars = max(100, min(snippet_chars, 2000))
        manifest_path = self._root / "manifest.json"
        if not manifest_path.is_file():
            return {"ok": False, "error": "mp_reference_unavailable", "items": []}
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        terms = list(dict.fromkeys(query.casefold().split()))
        documents = []
        for document in manifest["documents"]:
            if not document["ok"]:
                continue
            content = (self._root / document["markdown"]).read_text(encoding="utf-8")
            title = document["title"].casefold()
            haystack = f"{title}\n{content}".casefold()
            coverage = sum(term in haystack for term in terms)
            if coverage:
                documents.append((document, content, title, haystack, coverage))
        exact = [item for item in documents if item[4] == len(terms)]
        match_mode = "and" if exact or len(terms) == 1 else "or_fallback"
        candidates = exact or documents
        matches = []
        for document, content, title, haystack, coverage in candidates:
            frequency = sum(haystack.count(term) for term in terms)
            title_hits = sum(term in title for term in terms)
            first = min((haystack.find(term) for term in terms if haystack.find(term) >= 0), default=0)
            start = max(0, first - 100)
            snippet = content[start:start + snippet_chars].replace("\n", " ").strip()
            matches.append({
                "id": document["id"],
                "title": document["title"],
                "url": document["url"],
                "page": document["markdown"],
                "section_path": document["section_path"],
                "snippet": snippet,
                "score": frequency,
                "_coverage": coverage,
                "_title_hits": title_hits,
            })
        matches.sort(key=lambda item: (-item["_coverage"], -item["_title_hits"], -item["score"], item["id"]))
        items = [{
            key: value for key, value in item.items() if not key.startswith("_")
        } for item in matches[:limit]]
        return {
            "ok": True,
            "query": query,
            "provider_mode": "lexical",
            "match_mode": match_mode if items else "none",
            "items": items,
            "total": len(matches),
        }
