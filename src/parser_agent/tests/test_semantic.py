import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from tests.examples.cisco_registry import build_cisco_snapshot, publish_cisco
from parser_agent.domain import FieldSpec, ParserResponse, ResearchReport, StructureNode
from parser_agent.services.semantic import documents, search, search_many
from tests.characterization_support import characterization_snapshot


class FakeEmbeddings:
    def __init__(self, error=None):
        self.error = error
        self.embeddings = self

    def create(self, model, input):
        if self.error:
            raise self.error
        if not isinstance(input, str):
            data = []
            for text in input:
                data.extend(self.create(model, text).data)
            return type("Response", (), {"data": data})()
        vector = [1.0, 0.0] if "cisco" in input.lower() else [0.0, 1.0]
        return type("Response", (), {"data": [type("Item", (), {"embedding": vector})()]})()


@pytest.mark.acceptance
def test_semantic_index_and_ranking_use_descriptions(postgres_registry, monkeypatch):
    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    monkeypatch.setenv("EMBED_API_MODEL", "fake")
    monkeypatch.setattr("parser_agent.services.semantic.embedding_client", lambda *args, **kwargs: FakeEmbeddings())
    result = publish_cisco()
    snapshot = postgres_registry.load_active()
    assert result["semantic_index"]["mode"] == "semantic"
    assert postgres_registry.counts()["semantic_embeddings"] == len(documents(snapshot))
    assert any(item["kind"] == "family" for item in documents(snapshot))
    assert any(item["kind"] == "layer" for item in documents(snapshot))
    assert any(item["kind"] == "field" for item in documents(snapshot))
    assert any(item["kind"] == "evidence" for item in documents(snapshot))
    ranked = search(snapshot, "cisco firewall deny", kinds={"parser"})
    assert ranked["mode"] == "semantic"
    assert any(item["kind"] == "parser" and item["score"] > 0 for item in ranked["candidates"])
    fields = search(snapshot, "source IP address", kinds={"field"})
    assert any(item["kind"] == "field" for item in fields["candidates"])


@pytest.mark.acceptance
def test_semantic_index_updates_existing_entity_without_duplicate(postgres_registry, monkeypatch):
    from parser_agent.engine import build_snapshot
    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    monkeypatch.setenv("EMBED_API_MODEL", "fake")
    monkeypatch.setattr("parser_agent.services.semantic.embedding_client", lambda *args, **kwargs: FakeEmbeddings())
    assert publish_cisco()["version"] == 1
    active = postgres_registry.load_active()
    atom = next(item for item in active.atoms if item.name == "SYSLOG_PRI")
    updated = atom.model_copy(update={"description": "Updated priority description"})
    draft = build_snapshot(active, atoms=[updated])
    saved = postgres_registry.save_draft(draft)
    result = postgres_registry.publish_draft(saved["draft_id"])
    assert result["ok"] is True
    assert result["version"] == 2
    assert postgres_registry.counts()["semantic_embeddings"] == len(documents(postgres_registry.load_active()))


@pytest.mark.acceptance
def test_provider_failure_blocks_publication_and_reports_fallback(postgres_registry, monkeypatch):
    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    monkeypatch.setenv("EMBED_API_MODEL", "fake")
    monkeypatch.setattr("parser_agent.services.semantic.embedding_client", lambda *args, **kwargs: FakeEmbeddings(RuntimeError("provider down")))
    snapshot = build_cisco_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    result = postgres_registry.publish_draft(saved["draft_id"])
    assert result["ok"] is False
    assert result["error"] == "semantic_index_failed"
    assert result["semantic_index"]["mode"] == "lexical_fallback"
    assert postgres_registry.load_active().version == 0
    ranked = search(snapshot, "cisco")
    assert ranked["mode"] == "lexical_fallback:RuntimeError"
    assert ranked["candidates"]


@pytest.mark.acceptance
def test_replay_does_not_construct_embedding_client(postgres_registry, tmp_path, monkeypatch):
    publish_cisco()
    snapshot = postgres_registry.load_active()
    raw = snapshot.parsers[0].evidence[0].raw
    source = tmp_path / "one.log"
    source.write_text(raw + "\n", encoding="utf-8")
    monkeypatch.setattr("parser_agent.services.semantic.embedding_client", lambda: (_ for _ in ()).throw(AssertionError("network forbidden")))
    environment = dict(os.environ)
    environment["PARSER_AI_API_KEY"] = "offline-test"
    completed = subprocess.run(
        [sys.executable, "-m", "parser_agent.entrypoints.corpus", str(source), "--run-name", "pytest-semantic-replay"],
        cwd=Path.cwd(),
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    summary_path = Path("tmp/pytest-semantic-replay.replay.summary.json")
    progress_path = Path("tmp/pytest-semantic-replay.progress.jsonl")
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        assert summary["covered_this_run"] == 1
        assert summary["model_calls"] == 0
        assert summary["total_tokens"] == 0
    finally:
        summary_path.unlink(missing_ok=True)
        progress_path.unlink(missing_ok=True)


def test_embedding_settings_prefer_process_env_over_env_file(monkeypatch, tmp_path):
    import parser_agent.services.semantic as registry_semantic

    monkeypatch.chdir(tmp_path)
    Path(".env").write_text(
        "EMBED_API_MODEL=file-model\n"
        "EMBED_API_BASE_URL=http://file.local\n"
        "EMBED_API_KEY=file-key\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    # Единый приоритет экосистемы: process env важнее выбранного env-файла.
    monkeypatch.setenv("EMBED_API_MODEL", "live-model")
    monkeypatch.setenv("EMBED_API_BASE_URL", "http://live.local")
    monkeypatch.setenv("EMBED_API_KEY", "live-key")
    captured = {}

    class FakeOpenAI:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr("parser_agent.services.semantic.OpenAI", FakeOpenAI)
    client = registry_semantic.embedding_client()
    assert isinstance(client, FakeOpenAI)
    assert captured == {
        "base_url": "http://live.local",
        "api_key": "live-key",
        "timeout": 30.0,
        "max_retries": 2,
    }
    assert registry_semantic.model_name() == "live-model"


@pytest.mark.acceptance
def test_research_report_is_indexed_and_searchable(postgres_registry, monkeypatch):
    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    monkeypatch.setattr("parser_agent.services.semantic.embedding_client", lambda *args, **kwargs: FakeEmbeddings())
    publish_cisco()
    snapshot = postgres_registry.load_active()
    report = ResearchReport(
        essence="Observed ACL action semantics",
        structure=[StructureNode(path="$.action", format="Action token", confidence="observed")],
        record_schema=[FieldSpec(name="action", source="$.action", description="ACL action")],
    )
    saved = postgres_registry.save_research(
        ParserResponse(decision="new_branch", parser_id="cisco.action", reason="New semantic branch"),
        report,
    )
    assert saved["semantic_index"]["mode"] == "semantic"
    record = postgres_registry.SemanticEmbeddingRecord
    with postgres_registry.Session(postgres_registry.engine()) as session:
        from sqlalchemy import select
        stored = session.scalars(select(record).where(record.entity_kind == "research")).all()
    assert len(stored) == 1
    ranked = search(snapshot, "ACL action semantics", kinds={"research"})
    assert ranked["candidates"][0]["id"] == str(saved["id"])


def test_semantic_preflight_checks_real_vector(monkeypatch):
    from parser_agent.services.semantic import preflight

    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    monkeypatch.setenv("EMBED_API_MODEL", "embedding")
    monkeypatch.setattr("parser_agent.services.semantic.embedding_client", lambda *args, **kwargs: FakeEmbeddings())
    assert preflight() == {"ok": True, "mode": "semantic", "model": "embedding", "dimension": 2}
    monkeypatch.setattr("parser_agent.services.semantic.embedding_client", lambda *args, **kwargs: FakeEmbeddings(RuntimeError("provider down")))
    assert preflight()["ok"] is False


def test_non_finite_embedding_uses_honest_lexical_fallback(postgres_registry, monkeypatch):
    import parser_agent.services.semantic as semantic

    class NonFiniteEmbeddings(FakeEmbeddings):
        def create(self, model, input):
            item = type("Item", (), {"embedding": [float("nan"), 1.0]})
            return type("Response", (), {"data": [item]})()

    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    monkeypatch.setattr(semantic, "model_name", lambda: "fake")
    monkeypatch.setattr(semantic, "embedding_client", lambda *args, **kwargs: NonFiniteEmbeddings())
    with pytest.raises(ValueError, match="embedding_provider_invalid_vector"):
        semantic.normalize_vector([float("nan"), 1.0])
    ranked = search(characterization_snapshot(), "cisco")
    assert ranked["mode"] == "lexical_fallback:ValueError:embedding_provider_invalid_vector"
    assert ranked["candidates"]


def test_embedding_dimension_mismatch_uses_honest_lexical_fallback(postgres_registry, monkeypatch):
    import parser_agent.services.semantic as semantic

    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    monkeypatch.setenv("EMBED_API_MODEL", "fake")
    monkeypatch.setattr(semantic, "model_name", lambda: "fake")
    monkeypatch.setattr(semantic, "embedding_client", lambda *args, **kwargs: FakeEmbeddings())
    snapshot = characterization_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["ok"] is True
    snapshot = postgres_registry.load_active()
    with postgres_registry.Session(postgres_registry.engine()) as session:
        for record in semantic.registry_storage.all_embeddings(session, "fake"):
            record.vector = [1.0]
        session.commit()

    ranked = search(snapshot, "cisco")
    assert ranked["mode"] == "lexical_fallback:embedding_provider_dimension_mismatch"
    assert ranked["mode"].split(":")[-1] == "embedding_provider_dimension_mismatch"
    assert ranked["candidates"]


@pytest.mark.acceptance
def test_search_many_encodes_query_once(postgres_registry, monkeypatch):
    import parser_agent.services.semantic as registry_semantic

    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    monkeypatch.setattr(registry_semantic, "embedding_client", lambda *args, **kwargs: FakeEmbeddings())
    publish_cisco()
    snapshot = postgres_registry.load_active()
    calls = 0
    encode = registry_semantic.encode

    def counted_encode(client, text):
        nonlocal calls
        calls += 1
        return encode(client, text)

    monkeypatch.setattr(registry_semantic, "encode", counted_encode)
    result = search_many(snapshot, "cisco", [{"kinds": {"family"}}, {"kinds": {"parser"}}])
    assert calls == 1
    assert len(result["results"]) == 2
    assert all(result["results"][index]["candidates"] for index in range(2))


@pytest.mark.acceptance
def test_interactive_search_bounds_provider_timeout(postgres_registry, monkeypatch):
    import parser_agent.services.semantic as registry_semantic

    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    monkeypatch.setenv("EMBED_API_MODEL", "fake")
    calls = []

    def fake_client(**kwargs):
        calls.append(kwargs)
        return FakeEmbeddings()

    monkeypatch.setattr(registry_semantic, "embedding_client", fake_client)
    publish_cisco()
    snapshot = postgres_registry.load_active()
    calls.clear()
    ranked = search(snapshot, "cisco", kinds={"parser"})
    assert ranked["mode"] == "semantic"
    assert calls == [{"timeout": 8.0, "max_retries": 0}]


@pytest.mark.acceptance
def test_index_failure_after_query_uses_lexical_and_rolls_back(postgres_registry, monkeypatch):
    import parser_agent.services.semantic as registry_semantic
    from sqlalchemy import select

    class IndexFailureEmbeddings(FakeEmbeddings):
        def create(self, model, input):
            if isinstance(input, str) and input.startswith("Parser:"):
                raise RuntimeError("index provider down")
            return super().create(model, input)

    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    monkeypatch.setenv("EMBED_API_MODEL", "fake")
    monkeypatch.setattr(registry_semantic, "embedding_client", lambda *args, **kwargs: IndexFailureEmbeddings())
    snapshot = build_cisco_snapshot()
    ranked = search(snapshot, "cisco", kinds={"parser"})
    assert ranked["mode"] == "lexical_fallback:RuntimeError"
    assert ranked["candidates"]
    with postgres_registry.Session(postgres_registry.engine()) as session:
        assert session.scalars(select(registry_semantic.registry_storage.SemanticEmbeddingRecord)).all() == []


def test_semantic_index_batches_and_skips_unchanged_snapshot(postgres_registry, monkeypatch):
    import parser_agent.services.semantic as semantic

    class BatchEmbeddings(FakeEmbeddings):
        def __init__(self):
            super().__init__()
            self.inputs = []

        def create(self, model, input):
            if isinstance(input, list):
                self.inputs.append(input)
            return super().create(model, input)

    client = BatchEmbeddings()
    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    monkeypatch.setenv("EMBED_API_MODEL", "fake")
    monkeypatch.setattr(semantic, "embedding_client", lambda *args, **kwargs: client)
    snapshot = characterization_snapshot()
    first = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(first["draft_id"])["ok"] is True
    assert len(client.inputs) == 1
    assert isinstance(client.inputs[0], list)

    client.inputs.clear()
    second = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(second["draft_id"])["status"] == "unchanged"
    assert client.inputs == []


def test_semantic_index_bulk_loads_existing_rows(postgres_registry, monkeypatch):
    import parser_agent.services.semantic as semantic

    client = FakeEmbeddings()
    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    monkeypatch.setenv("EMBED_API_MODEL", "fake")
    loads = 0
    all_embeddings = semantic.registry_storage.all_embeddings

    def counted_all_embeddings(session, model_name):
        nonlocal loads
        loads += 1
        return all_embeddings(session, model_name)

    def unexpected_per_document_lookup(*args, **kwargs):
        raise AssertionError("per-document embedding lookup is forbidden")

    monkeypatch.setattr(semantic.registry_storage, "all_embeddings", counted_all_embeddings)
    monkeypatch.setattr(semantic.registry_storage, "find_embedding", unexpected_per_document_lookup)
    with postgres_registry.Session(postgres_registry.engine()) as session:
        result = semantic.index_snapshot(session, characterization_snapshot(), client=client)
        session.commit()
    assert result["ok"] is True
    assert loads == 1


def test_semantic_index_isolates_models_across_a_b_a(postgres_registry, monkeypatch):
    import parser_agent.services.semantic as semantic

    class ModelBatchEmbeddings(FakeEmbeddings):
        def __init__(self):
            super().__init__()
            self.batch_models = []

        def create(self, model, input):
            if isinstance(input, list):
                self.batch_models.append(model)
            return super().create(model, input)

    client = ModelBatchEmbeddings()
    current_model = "model-a"
    monkeypatch.setattr(semantic, "model_name", lambda: current_model)
    snapshot = characterization_snapshot()
    expected_ids = {(item["kind"], item["id"]) for item in semantic.documents(snapshot)}
    with postgres_registry.Session(postgres_registry.engine()) as session:
        for current_model in ("model-a", "model-b", "model-a"):
            result = semantic.index_snapshot(session, snapshot, client=client)
            assert result["ok"] is True
        session.commit()
        model_a = semantic.registry_storage.all_embeddings(session, "model-a")
        model_b = semantic.registry_storage.all_embeddings(session, "model-b")
    assert client.batch_models == ["model-a", "model-b"]
    assert {(item.entity_kind, item.entity_id) for item in model_a} == expected_ids
    assert {(item.entity_kind, item.entity_id) for item in model_b} == expected_ids


def test_parallel_embedding_upsert_is_atomic(postgres_registry):
    from concurrent.futures import ThreadPoolExecutor
    from parser_agent.storage import semantic_index

    document = {"kind": "parser", "id": "test.parallel", "content_hash": "hash-1"}
    with ThreadPoolExecutor(max_workers=8) as pool:
        jobs = [pool.submit(_upsert_embedding, document) for _ in range(8)]
        assert all(job.result() for job in jobs)
    with postgres_registry.session_scope() as session:
        record = semantic_index.find_embedding(session, "parser", "test.parallel", "fake")
        content_hash = record.content_hash if record is not None else None
    assert content_hash == "hash-1"


def _upsert_embedding(document):
    from parser_agent.services.runtime import runtime
    from parser_agent.storage import semantic_index

    with runtime.session_scope() as session:
        semantic_index.upsert_embedding(session, document, "fake", [1.0])
    return True
