from types import SimpleNamespace

import pytest

from normalization_agent.services.runtime import RuntimeNormalization
from sqlalchemy.orm import Session

from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy
from taxonomy_agent.storage.db import engine
from taxonomy_agent.storage.semantic_index import count_embeddings, index_state


pytestmark = [pytest.mark.mp, pytest.mark.reference_mp_siem_8_0]


class PersistentFakeEmbeddings:
    def __init__(self, *, fail: bool = False, fail_after_batches: int | None = None):
        self.embeddings = self
        self.fail = fail
        self.fail_after_batches = fail_after_batches
        self.batch_calls = 0
        self.query_calls = 0

    def create(self, model, input):
        texts = input if isinstance(input, list) else [input]
        if isinstance(input, list):
            self.batch_calls += 1
        else:
            self.query_calls += 1
        if self.fail or (self.fail_after_batches is not None and self.batch_calls > self.fail_after_batches):
            raise RuntimeError("provider unavailable")
        data = []
        for text in texts:
            vector = [1.0, 0.0] if text == "peer endpoint" or '"id":"field:src.port"' in text else [0.0, 1.0]
            data.append(SimpleNamespace(embedding=vector))
        return SimpleNamespace(data=data)


class IncompletePersistentFakeEmbeddings(PersistentFakeEmbeddings):
    def create(self, model, input):
        response = super().create(model, input)
        if isinstance(input, list):
            response.data.pop()
        return response


def _service(normalization_service: RuntimeNormalization, client, monkeypatch, tmp_path) -> RuntimeMpTaxonomy:
    return RuntimeMpTaxonomy(
        normalization_service,
        taxonomy="mp_siem_8.0",
        embedding_client=client,
        embedding_model="persistent-fake",
        semantic_mode="auto",
    )


def test_semantic_index_persists_all_666_documents_and_is_reused(
    normalization_service: RuntimeNormalization,
    candidate: TaxonomySnapshot,
    monkeypatch,
    tmp_path,
):
    client = PersistentFakeEmbeddings()
    service = _service(normalization_service, client, monkeypatch, tmp_path)
    saved = service.save_draft(candidate, normalization_release=1)
    published = service.publish_draft(saved["draft_id"])
    assert published["ok"] is True, published
    assert published["semantic_index"] == {
        "ok": True,
        "mode": "semantic",
        "model": "persistent-fake",
        "indexed": 666,
    }
    assert client.batch_calls == 21  # 666 documents / 32 per provider batch
    with Session(engine()) as session:
        assert count_embeddings(session, "persistent-fake") == 666
        assert index_state(session, "persistent-fake")

    found = service.search_semantic("peer endpoint", kind="field")
    assert found["provider_mode"] == "semantic"
    assert found["indexed"] == 666
    assert found["items"][0]["id"] == "field:src.port"
    assert client.batch_calls == 21  # 666 documents / 32 per provider batch
    assert client.query_calls == 1

    reloaded = RuntimeMpTaxonomy(
        normalization_service,
        taxonomy="mp_siem_8.0",
        embedding_client=client,
        embedding_model="persistent-fake",
        semantic_mode="auto",
    )
    hybrid = reloaded.search_hybrid("src.port", kind="field", limit=1000)
    assert hybrid["provider_mode"] == "semantic"
    assert next(item for item in hybrid["items"] if item["id"] == "field:src.port")["exact_score"] == 1.0
    assert client.batch_calls == 21  # 666 documents / 32 per provider batch
    assert reloaded.status()["semantic_embeddings"] == 666
    assert reloaded.status()["semantic_indexed"] is True


def test_prewarm_bulk_loads_index_and_warm_searches_reuse_service_and_vectors(
    normalization_service: RuntimeNormalization,
    monkeypatch,
    tmp_path,
):
    client = PersistentFakeEmbeddings()
    service = _service(normalization_service, client, monkeypatch, tmp_path)

    def unexpected_per_document_lookup(*args, **kwargs):
        raise AssertionError("per-document embedding lookup is forbidden")

    monkeypatch.setattr(
        "taxonomy_agent.services.semantic.semantic_index.find_embedding",
        unexpected_per_document_lookup,
    )
    warmed = service.prewarm()
    assert warmed == {
        "ok": True,
        "content_hash": service.load_active().content_hash,
        "embedding_model": "persistent-fake",
        "indexed": 666,
        "provider_mode": "semantic",
    }
    assert client.batch_calls == 21  # 666 documents / 32 per provider batch
    assert client.query_calls == 0

    def unexpected_reload(*args, **kwargs):
        raise AssertionError("warm search must not reload or rebuild the semantic index")

    monkeypatch.setattr("taxonomy_agent.services.mp.runtime.index_snapshot", unexpected_reload)
    monkeypatch.setattr("taxonomy_agent.services.mp.runtime.semantic_index.all_embeddings", unexpected_reload)
    monkeypatch.setattr("taxonomy_agent.services.search.build_taxonomy_documents", unexpected_reload)
    first = service.search_semantic("peer endpoint", kind="field")
    second = service.search_hybrid("src.port", kind="field", limit=1000)
    assert first["provider_mode"] == "semantic"
    assert first["items"][0]["id"] == "field:src.port"
    assert second["provider_mode"] == "semantic"
    assert next(item for item in second["items"] if item["id"] == "field:src.port")["exact_score"] == 1.0
    assert client.batch_calls == 21  # 666 documents / 32 per provider batch
    assert client.query_calls == 2


def test_provider_failure_rolls_back_release_metadata_draft_and_partial_vectors(
    normalization_service: RuntimeNormalization,
    candidate: TaxonomySnapshot,
    monkeypatch,
    tmp_path,
):
    client = PersistentFakeEmbeddings(fail_after_batches=1)
    service = _service(normalization_service, client, monkeypatch, tmp_path)
    saved = service.save_draft(candidate, normalization_release=1)
    result = service.publish_draft(saved["draft_id"])
    assert result["ok"] is False
    assert result["error"] == "semantic_index_failed"
    assert result["semantic_index"]["error"] == "RuntimeError"
    assert service.load_active().version == 0
    assert service.get_draft(saved["draft_id"])["status"] == "draft"
    with Session(engine()) as session:
        assert count_embeddings(session, "persistent-fake") == 0
        assert index_state(session, "persistent-fake") is None


def test_provider_batch_mismatch_preserves_public_error_and_rolls_back(
    normalization_service: RuntimeNormalization,
    candidate: TaxonomySnapshot,
    monkeypatch,
    tmp_path,
):
    client = IncompletePersistentFakeEmbeddings()
    service = _service(normalization_service, client, monkeypatch, tmp_path)
    saved = service.save_draft(candidate, normalization_release=1)
    result = service.publish_draft(saved["draft_id"])
    assert result["ok"] is False
    assert result["error"] == "semantic_index_failed"
    assert result["semantic_index"]["error"] == "embedding_provider_batch_size_mismatch"
    assert service.load_active().version == 0
    assert service.get_draft(saved["draft_id"])["status"] == "draft"


def test_runtime_search_remains_read_only_with_honest_lexical_fallback(
    normalization_service: RuntimeNormalization,
    monkeypatch,
    tmp_path,
):
    client = PersistentFakeEmbeddings(fail=True)
    service = _service(normalization_service, client, monkeypatch, tmp_path)
    result = service.search_semantic("src.port", kind="field")
    assert result["ok"] is True
    assert result["provider_mode"] == "lexical_fallback:RuntimeError"
    assert result["items"][0]["id"] == "field:src.port"
    with Session(engine()) as session:
        assert count_embeddings(session, "persistent-fake") == 0
        assert index_state(session, "persistent-fake") is None

    exact = service.search_ordinary("src.port", kind="field")
    assert exact["provider_mode"] == "lexical"
    assert exact["items"][0]["id"] == "field:src.port"
