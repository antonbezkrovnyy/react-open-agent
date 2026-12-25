from types import SimpleNamespace

import pytest

from normalization_agent.services import semantic
from normalization_agent.storage.releases import load_active, load_release
from normalization_agent.storage.drafts import save_draft
from normalization_agent.services.publication import publish_draft
from tests.test_normalization import runtime_snapshot


class FakeEmbeddings:
    def __init__(self):
        self.calls = 0
        self.embeddings = self

    @staticmethod
    def _vector(text):
        if text == "peer endpoint" or "source_port" in text:
            return [1.0, 0.0]
        return [0.0, 1.0]

    def create(self, model, input):
        self.calls += 1
        texts = input if isinstance(input, list) else [input]
        return SimpleNamespace(data=[SimpleNamespace(embedding=self._vector(text)) for text in texts])


def semantic_provider(monkeypatch):
    client = FakeEmbeddings()
    monkeypatch.setenv("NORMALIZATION_SEMANTIC_MODE", "semantic")
    monkeypatch.setattr(semantic, "embedding_client", lambda **kwargs: client)
    monkeypatch.setattr(semantic, "model_name", lambda: "fake-embeddings")
    return client


def test_release_indexes_all_entity_types_with_english_documents(postgres_registry, monkeypatch):
    client = semantic_provider(monkeypatch)
    parser_snapshot, snapshot = runtime_snapshot()
    port = next(field for field in snapshot.normalization_fields if field.name == "source_port")
    port = port.model_copy(update={"description": "Порт источника", "description_en": "Peer source port"})
    snapshot = snapshot.model_copy(update={
        "normalization_fields": [port if field.name == port.name else field for field in snapshot.normalization_fields],
    })
    saved = save_draft(snapshot, parser_release=parser_snapshot.version)
    published = publish_draft(saved["draft_id"], parser_snapshot)
    assert published["ok"] is True, published
    assert published["semantic_index"]["mode"] == "semantic"
    assert published["semantic_index"]["indexed"] == 8
    port_document = next(item for item in semantic.documents(snapshot) if item["kind"] == "field" and item["id"] == "source_port")
    assert "Peer source port" in port_document["text"]
    assert "Порт источника" not in port_document["text"]
    assert client.calls > 0

    found = semantic.search_entities(snapshot, "peer endpoint", "field", mode="semantic")
    assert found["provider_mode"] == "semantic"
    assert found["items"][0]["name"] == "source_port"
    assert found["items"][0]["parser_ids"] == ["test.auth"]
    calls = client.calls
    repeated = semantic.search_entities(snapshot, "peer endpoint", "field", mode="semantic")
    assert repeated["items"][0]["name"] == "source_port"
    assert client.calls == calls + 1


def test_index_uses_configured_embedding_batch_size(postgres_registry, monkeypatch):
    class BatchClient(FakeEmbeddings):
        def __init__(self):
            super().__init__()
            self.batch_sizes = []

        def create(self, model, input):
            self.batch_sizes.append(len(input) if isinstance(input, list) else 1)
            return super().create(model, input)

    client = BatchClient()
    monkeypatch.setenv("NORMALIZATION_SEMANTIC_MODE", "semantic")
    monkeypatch.setenv("PARSER_EMBED_BATCH_SIZE", "1")
    monkeypatch.setattr(semantic, "embedding_client", lambda **kwargs: client)
    monkeypatch.setattr(semantic, "model_name", lambda: "fake-embeddings")
    parser_snapshot, snapshot = runtime_snapshot()
    saved = save_draft(snapshot, parser_release=parser_snapshot.version)

    published = publish_draft(saved["draft_id"], parser_snapshot)

    assert published["ok"] is True, published
    assert client.batch_sizes == [1] * 8


def test_embedding_batch_cardinality_error_is_observable(postgres_registry, monkeypatch):
    semantic_provider(monkeypatch)
    monkeypatch.setattr(semantic, "encode_many", lambda *args: [])
    parser_snapshot, snapshot = runtime_snapshot()
    saved = save_draft(snapshot, parser_release=parser_snapshot.version)

    result = publish_draft(saved["draft_id"], parser_snapshot)

    assert result["ok"] is False
    assert result["error"] == "semantic_index_failed"
    assert result["semantic_index"]["detail"] == "embedding_provider_batch_size_mismatch"


def test_search_and_inspect_cover_value_set_lookup_transform_component_and_profile(postgres_registry, monkeypatch):
    semantic_provider(monkeypatch)
    parser_snapshot, snapshot = runtime_snapshot()
    for kind, query, entity_id in (
        ("lookup", "result words", "auth_result_words"),
        ("transform", "integer", "to_integer"),
        ("profile", "test auth", "test.auth"),
    ):
        result = semantic.search_entities(snapshot, query, kind, mode="hybrid")
        assert result["items"][0]["id"] == entity_id
        if kind == "profile":
            assert "evidence" not in result["items"][0]
            assert result["items"][0]["evidence_count"] == 1
        if kind == "transform":
            assert "positive_examples" not in result["items"][0]
            assert result["items"][0]["positive_example_count"] == 1
        inspected = semantic.inspect_entity(snapshot, kind, entity_id)
        assert inspected["ok"] is True
        assert inspected["parser_ids"] == ["test.auth"]
    assert semantic.inspect_entity(snapshot, "component", "missing")["error"] == "normalization_entity_not_found"


def test_changed_definition_gets_new_release_and_new_embedding_hash(postgres_registry, monkeypatch):
    semantic_provider(monkeypatch)
    parser_snapshot, snapshot = runtime_snapshot()
    first = save_draft(snapshot, parser_release=parser_snapshot.version)
    first_published = publish_draft(first["draft_id"], parser_snapshot)
    assert first_published["ok"] is True, first_published
    old_record = semantic.inspect_entity(snapshot, "field", "event")
    changed = snapshot.model_copy(update={
        "normalization_fields": [
            field.model_copy(update={"description_en": "Observed authentication event verb"})
            if field.name == "event" else field
            for field in snapshot.normalization_fields
        ],
    })
    second = save_draft(changed, base_release=1, parser_release=parser_snapshot.version)
    published = publish_draft(second["draft_id"], parser_snapshot)
    assert published["ok"] is True, published
    assert published["version"] == 2
    assert load_release(1).content_hash() == snapshot.content_hash()
    assert load_active().version == 2
    assert old_record["entity"]["description_en"] != semantic.inspect_entity(load_active(), "field", "event")["entity"]["description_en"]
    old_document = next(item for item in semantic.documents(snapshot) if item["kind"] == "field" and item["id"] == "event")
    new_document = next(item for item in semantic.documents(load_active()) if item["kind"] == "field" and item["id"] == "event")
    assert old_document["content_hash"] != new_document["content_hash"]


def test_lexical_fallback_is_explicit_without_embeddings(postgres_registry, monkeypatch):
    monkeypatch.setenv("NORMALIZATION_SEMANTIC_MODE", "lexical")
    _, snapshot = runtime_snapshot()
    result = semantic.search_entities(snapshot, "source port", "field", mode="semantic")
    assert result["provider_mode"] == "lexical"
    assert result["items"][0]["name"] == "source_port"
    assert semantic.preflight() == {"ok": True, "mode": "lexical"}


def test_preflight_reports_missing_embedding_client(monkeypatch):
    monkeypatch.setenv("NORMALIZATION_SEMANTIC_MODE", "auto")
    monkeypatch.setattr(semantic, "embedding_client", lambda **kwargs: None)

    assert semantic.preflight() == {"ok": False, "error": "embedding_client_unavailable"}


def test_research_uses_same_semantic_index(postgres_registry, monkeypatch):
    semantic_provider(monkeypatch)
    parser_snapshot, snapshot = runtime_snapshot()
    from normalization_agent.storage.research import finish_research, start_research
    from normalization_agent.services.research import capture_evidence
    from tests.test_normalization import RAW
    evidence = capture_evidence(parser_snapshot, "test.auth", RAW)["evidence"]
    started = start_research(evidence, "Normalize peer endpoint", 0)
    finish_research(started["research_id"], {
        "ok": True,
        "text": "Mapped source_port as an integer peer endpoint." + "x" * semantic.MAX_RESEARCH_RESULT_CHARS,
        "preview": {"raw": RAW, "normalized": {"source_port": 22}, "errors": []},
        "work": {"raw": RAW, "large": "x" * (semantic.MAX_EMBEDDING_DOCUMENT_CHARS + 100)},
        "model_metrics": {},
    })
    from normalization_agent.storage.db import Session, engine
    from normalization_agent.storage.models import NormalizationResearchRecord
    with Session(engine()) as session:
        records = session.query(NormalizationResearchRecord).all()
    document = next(item for item in semantic.documents(snapshot, records) if item["kind"] == "research")
    assert len(document["text"]) <= semantic.MAX_EMBEDDING_DOCUMENT_CHARS
    assert '"work"' not in document["text"]
    assert '"raw"' not in document["text"]
    result = semantic.search_research(snapshot, "peer endpoint")
    assert result["provider_mode"] == "semantic"
    assert result["items"][0]["research_id"] == started["research_id"]
    assert len(result["items"][0]["text"]) == semantic.MAX_RESEARCH_RESULT_CHARS
    assert result["items"][0]["text_truncated"] is True
    scoped = semantic.search_research(snapshot, "peer endpoint", parser_id="other.parser")
    assert scoped["items"] == []


def test_existing_database_upgrades_from_initial_schema_to_semantic_index(tmp_path, monkeypatch):
    from sqlalchemy import inspect
    from normalization_agent.storage.db import engine
    from normalization_agent.storage.migrations import migrate
    target = engine()
    migrate(target, "0001")
    assert "normalization_semantic_embeddings" not in inspect(target).get_table_names()
    migrate(target)
    assert "normalization_semantic_embeddings" in inspect(target).get_table_names()


def test_semantic_index_failure_blocks_release_atomically(postgres_registry, monkeypatch):
    semantic_provider(monkeypatch)
    def fail(*args):
        raise RuntimeError("embedding unavailable")
    monkeypatch.setattr(semantic, "encode_many", fail)
    parser_snapshot, snapshot = runtime_snapshot()
    saved = save_draft(snapshot, parser_release=parser_snapshot.version)
    result = publish_draft(saved["draft_id"], parser_snapshot)
    assert result["ok"] is False
    assert result["error"] == "semantic_index_failed"
    assert load_active().version == 0


def test_embedding_client_config_error_is_lexical_fallback_not_tool_failure(postgres_registry, monkeypatch):
    monkeypatch.setenv("NORMALIZATION_SEMANTIC_MODE", "auto")
    def fail(**kwargs):
        raise KeyError("config")
    monkeypatch.setattr(semantic, "embedding_client", fail)
    _, snapshot = runtime_snapshot()
    result = semantic.search_entities(snapshot, "source port", "field", mode="semantic")
    assert result["provider_mode"] == "lexical_fallback:KeyError"
    assert result["items"][0]["name"] == "source_port"


def test_normalization_semantic_mode_is_independent_from_parser_lexical_mode(monkeypatch):
    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "lexical")
    monkeypatch.setenv("NORMALIZATION_SEMANTIC_MODE", "auto")
    values = {
        "EMBED_API_MODEL": "embedding",
        "EMBED_API_BASE_URL": "https://embeddings.example/v1",
        "EMBED_API_KEY": "test-key",
    }
    monkeypatch.setattr(semantic.Settings, "config_value", staticmethod(lambda name: values.get(name)))
    monkeypatch.setattr(semantic, "OpenAI", lambda **kwargs: kwargs)
    client = semantic.embedding_client()
    assert client["base_url"] == "https://embeddings.example/v1"
    assert client["api_key"] == "test-key"


@pytest.mark.parametrize(
    ("vector", "code"),
    [
        ([float("nan"), 1.0], "embedding_provider_invalid_vector"),
        ([0.0, 0.0], "embedding_provider_returned_zero_vector"),
    ],
)
def test_invalid_embedding_vectors_are_rejected_by_real_encoder(vector, code):
    client = SimpleNamespace(embeddings=SimpleNamespace(
        create=lambda model, input: SimpleNamespace(data=[SimpleNamespace(embedding=vector)]),
    ))
    with pytest.raises(ValueError, match=code):
        semantic.encode(client, "evidence")


def test_query_dimension_mismatch_uses_honest_lexical_fallback(postgres_registry, monkeypatch):
    client = semantic_provider(monkeypatch)
    original_create = client.create

    def mismatched_query(model, input):
        if input == "mismatch":
            return SimpleNamespace(data=[SimpleNamespace(embedding=[1.0, 0.0, 0.0])])
        return original_create(model=model, input=input)

    monkeypatch.setattr(client, "create", mismatched_query)
    _, snapshot = runtime_snapshot()
    result = semantic.search_entities(snapshot, "mismatch", "field", mode="semantic")
    assert result["provider_mode"] == "lexical_fallback:embedding_provider_dimension_mismatch"
    assert result["provider_mode"].split(":", 1)[1] == "embedding_provider_dimension_mismatch"
    assert all(item["semantic_score"] is None for item in result["items"])


def test_parallel_schema_initialization_and_semantic_search_are_thread_safe(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    client = semantic_provider(monkeypatch)
    _, snapshot = runtime_snapshot()
    requests = [
        ("field", "source port"),
        ("lookup", "result words"),
        ("transform", "integer"),
    ] * 4

    def search(request):
        kind, query = request
        result = semantic.search_entities(snapshot, query, kind, mode="semantic")
        assert result["ok"] is True
        assert result["provider_mode"] == "semantic"
        assert result["items"]
        return result["items"][0]["id"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(search, requests))
    assert len(ids) == len(requests)
    assert client.calls > 0
