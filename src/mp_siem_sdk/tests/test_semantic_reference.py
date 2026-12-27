import json
from pathlib import Path

import pytest

from mp_siem_sdk import MpReferenceSearch
from mp_siem_sdk.services.semantic import SemanticIndex, normalize_vector


class _Embeddings:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def create(self, *, model, input):
        self.calls.append((model, list(input)))
        if self.fail == "count":
            raise ValueError("embedding_provider_count_mismatch")
        if self.fail:
            raise RuntimeError("provider unavailable")
        data = []
        for text in input:
            lowered = text.casefold()
            vector = [1.0, 0.0] if any(token in lowered for token in ("backup", "disaster", "recovery") ) else [0.0, 1.0]
            data.append(type("Embedding", (), {"embedding": vector})())
        return type("Response", (), {"data": data})()


class _Client:
    def __init__(self, fail=False):
        self.embeddings = _Embeddings(fail)


def _corpus(tmp_path: Path) -> None:
    documents = []
    for document_id, title, content in [
        ("1", "TEXT", "The TEXT keyword recognizes strings"),
        ("2", "Backup administration", "Backup schedule and retention settings"),
    ]:
        page = tmp_path / "pages" / f"{document_id}.md"
        page.parent.mkdir(exist_ok=True)
        page.write_text(content, encoding="utf-8")
        documents.append({
            "id": document_id,
            "title": title,
            "section_path": ["Reference", title],
            "url": f"https://example/{document_id}",
            "markdown": f"pages/{document_id}.md",
            "content_sha256": "x" * 64,
            "content_bytes": len(content),
            "ok": True,
        })
    (tmp_path / "manifest.json").write_text(json.dumps({"documents": documents}), encoding="utf-8")


def test_vector_normalization_uses_euclidean_norm() -> None:
    assert normalize_vector([3.0, 4.0]) == [0.6, 0.8]
    with pytest.raises(ValueError, match="embedding_provider_invalid_vector"):
        normalize_vector([float("nan"), 1.0])
    with pytest.raises(ValueError, match="embedding_provider_returned_zero_vector"):
        normalize_vector([0.0, 0.0])


def test_semantic_index_rejects_provider_cardinality_mismatch() -> None:
    client = _Client()
    client.embeddings.create = lambda *, model, input: type("Response", (), {"data": []})()
    with pytest.raises(ValueError, match="embedding_provider_count_mismatch"):
        SemanticIndex(client, "fake").ensure_complete({"doc": "text"})


def test_semantic_index_batches_no_more_than_provider_limit() -> None:
    client = _Client()
    SemanticIndex(client, "fake").ensure_complete({str(index): f"document {index}" for index in range(65)})
    assert [len(texts) for _model, texts in client.embeddings.calls] == [32, 32, 1]


def test_semantic_index_also_bounds_total_batch_characters() -> None:
    client = _Client()
    SemanticIndex(client, "fake").ensure_complete({
        "first": "x" * 60_000,
        "second": "y" * 60_000,
        "third": "z",
    })
    assert [len(texts) for _model, texts in client.embeddings.calls] == [1, 2]
    assert all(sum(len(text) for text in texts) <= 100_000 for _model, texts in client.embeddings.calls)


def test_semantic_index_persists_vectors_and_reloads_without_document_calls(tmp_path: Path) -> None:
    cache = tmp_path / "embeddings.json"
    documents = {"one": "first document", "two": "second document"}
    SemanticIndex(_Client(), "fake", cache).ensure_complete(documents)
    assert cache.is_file()

    reloaded_client = _Client()
    reloaded = SemanticIndex(reloaded_client, "fake", cache)
    reloaded.ensure_complete(documents)
    assert reloaded_client.embeddings.calls == []
    reloaded.query("query")
    assert len(reloaded_client.embeddings.calls) == 1


def test_semantic_index_reembeds_only_changed_documents(tmp_path: Path) -> None:
    cache = tmp_path / "embeddings.json"
    original = {"one": "first document", "two": "second document"}
    SemanticIndex(_Client(), "fake", cache).ensure_complete(original)
    previous_hash = json.loads(cache.read_text(encoding="utf-8"))["documents"]["two"]["content_hash"]
    changed_client = _Client()
    changed = SemanticIndex(changed_client, "fake", cache)
    changed.ensure_complete({"one": "first document", "two": "changed document"})
    assert [texts for _model, texts in changed_client.embeddings.calls] == [["changed document"]]
    reloaded = SemanticIndex(_Client(), "fake", cache)
    reloaded.ensure_complete({"one": "first document", "two": "changed document"})
    assert reloaded._content_hashes["two"] != previous_hash


def test_semantic_fallback_retrieves_concepts_and_reuses_index(tmp_path: Path) -> None:
    _corpus(tmp_path)
    client = _Client()
    search = MpReferenceSearch(tmp_path, embedding_client=client, embedding_model="fake")
    first = search.search("disaster recovery")
    assert first["provider_mode"] == "hybrid"
    assert first["items"][0]["title"] == "Backup administration"
    assert first["items"][0]["semantic_score"] == 1.0
    calls_after_first = len(client.embeddings.calls)
    second = search.search("disaster recovery")
    assert second["items"][0]["title"] == "Backup administration"
    assert len(client.embeddings.calls) == calls_after_first + 1


def test_changed_document_is_reembedded_after_initial_index(tmp_path: Path) -> None:
    _corpus(tmp_path)
    client = _Client()
    search = MpReferenceSearch(tmp_path, embedding_client=client, embedding_model="fake")
    first = search.search("backup")
    backup = next(item for item in first["items"] if item["id"] == "2")
    assert backup["semantic_score"] == 1.0

    (tmp_path / "pages" / "2.md").write_text("Generic networking", encoding="utf-8")
    changed = search.search("backup")
    changed_backup = next(item for item in changed["items"] if item["id"] == "2")
    assert changed["provider_mode"] == "hybrid"
    assert changed_backup["semantic_score"] == 0.0


def test_query_dimension_mismatch_stays_inside_lexical_fallback(tmp_path: Path, monkeypatch) -> None:
    _corpus(tmp_path)
    client = _Client()
    original_create = client.embeddings.create

    def mismatched_query(*, model, input):
        if list(input) == ["mismatch"]:
            data = [type("Embedding", (), {"embedding": [1.0, 0.0, 0.0]})()]
            return type("Response", (), {"data": data})()
        return original_create(model=model, input=input)

    monkeypatch.setattr(client.embeddings, "create", mismatched_query)
    search = MpReferenceSearch(tmp_path, embedding_client=client, embedding_model="fake")
    found = search.search("mismatch")
    assert found["ok"] is True
    assert found["provider_mode"] == "lexical_fallback:ValueError:embedding_provider_dimension_mismatch"
    assert all("semantic_score" not in item for item in found["items"])


def test_provider_failure_preserves_stable_diagnostic_code(tmp_path: Path) -> None:
    _corpus(tmp_path)
    search = MpReferenceSearch(tmp_path, embedding_client=_Client(fail="count"), embedding_model="fake")
    found = search.search("TEXT")
    assert found["provider_mode"] == "lexical_fallback:ValueError:embedding_provider_count_mismatch"
    assert found["warnings"] == [found["provider_mode"]]


def test_provider_failure_drops_semantic_only_candidates(tmp_path: Path) -> None:
    _corpus(tmp_path)
    search = MpReferenceSearch(tmp_path, embedding_client=_Client(fail=True), embedding_model="fake")
    found = search.search("term-that-does-not-occur")
    assert found["ok"] is True
    assert found["provider_mode"] == "lexical_fallback:RuntimeError"
    assert found["match_mode"] == "none"
    assert found["items"] == []
    assert found["total"] == 0


def test_provider_failure_is_honest_lexical_fallback(tmp_path: Path) -> None:
    _corpus(tmp_path)
    client = _Client(fail=True)
    search = MpReferenceSearch(tmp_path, embedding_client=client, embedding_model="fake")
    found = search.search("TEXT")
    assert found["provider_mode"] == "lexical_fallback:RuntimeError"
    assert found["items"][0]["title"] == "TEXT"
    assert found["warnings"] == ["lexical_fallback:RuntimeError"]
