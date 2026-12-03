import json
import os
from pathlib import Path
import subprocess
import sys

from examples.cisco_registry import publish_cisco
from registry_semantic import documents, search


class FakeEmbeddings:
    def __init__(self, error=None):
        self.error = error
        self.embeddings = self

    def create(self, model, input):
        if self.error:
            raise self.error
        vector = [1.0, 0.0] if "cisco" in input.lower() else [0.0, 1.0]
        return type("Response", (), {"data": [type("Item", (), {"embedding": vector})()]})()


def test_semantic_index_and_ranking_use_descriptions(postgres_registry, monkeypatch):
    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    monkeypatch.setenv("EMBED_API_MODEL", "fake")
    monkeypatch.setattr("registry_semantic.embedding_client", lambda: FakeEmbeddings())
    result = publish_cisco()
    snapshot = postgres_registry.load_active()
    assert result["semantic_index"]["mode"] == "semantic"
    assert postgres_registry.counts()["semantic_embeddings"] == len(documents(snapshot))
    ranked = search(snapshot, "cisco firewall deny")
    assert ranked["mode"] == "semantic"
    assert any(item["kind"] == "parser" and item["score"] > 0 for item in ranked["candidates"])


def test_semantic_index_updates_existing_entity_without_duplicate(postgres_registry, monkeypatch):
    from registry_runtime import build_snapshot
    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    monkeypatch.setenv("EMBED_API_MODEL", "fake")
    monkeypatch.setattr("registry_semantic.embedding_client", lambda: FakeEmbeddings())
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


def test_provider_failure_falls_back_without_blocking_publication(postgres_registry, monkeypatch):
    monkeypatch.setenv("PARSER_SEMANTIC_MODE", "auto")
    monkeypatch.setenv("EMBED_API_MODEL", "fake")
    monkeypatch.setattr("registry_semantic.embedding_client", lambda: FakeEmbeddings(RuntimeError("provider down")))
    result = publish_cisco()
    assert result["ok"] is True
    assert result["semantic_index"]["mode"] == "lexical_fallback"
    ranked = search(postgres_registry.load_active(), "cisco")
    assert ranked["mode"] == "lexical_fallback:RuntimeError"
    assert ranked["candidates"]


def test_replay_does_not_construct_embedding_client(postgres_registry, tmp_path, monkeypatch):
    publish_cisco()
    snapshot = postgres_registry.load_active()
    raw = snapshot.parsers[0].evidence[0].raw
    source = tmp_path / "one.log"
    source.write_text(raw + "\n", encoding="utf-8")
    monkeypatch.setattr("registry_semantic.embedding_client", lambda: (_ for _ in ()).throw(AssertionError("network forbidden")))
    environment = dict(os.environ)
    environment["PARSER_AI_API_KEY"] = "offline-test"
    completed = subprocess.run(
        [sys.executable, "corpus.py", str(source), "--run-name", "pytest-semantic-replay"],
        cwd=Path.cwd(),
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    summary_path = Path("research/pytest-semantic-replay.replay.summary.json")
    progress_path = Path("research/pytest-semantic-replay.progress.jsonl")
    try:
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        assert summary["covered_this_run"] == 1
        assert summary["model_calls"] == 0
        assert summary["total_tokens"] == 0
    finally:
        summary_path.unlink(missing_ok=True)
        progress_path.unlink(missing_ok=True)
