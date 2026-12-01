import json
from pathlib import Path

import pytest

import coordinated_corpus
import group_worker
import storage


@pytest.fixture(autouse=True)
def research_database(tmp_path, monkeypatch):
    monkeypatch.setenv("RESEARCH_DB", str(tmp_path / "global.db"))
    monkeypatch.setattr(coordinated_corpus.tools.semantic, "index_family", lambda *args: None)
    monkeypatch.setattr(coordinated_corpus.tools.semantic, "index_grok", lambda *args: None)


def pattern(name="WORD", definition=r"[A-Za-z]+", positive="alpha", negative="123"):
    return {
        "name": name,
        "definition": definition,
        "description": "test pattern",
        "positive_examples": [positive],
        "negative_examples": [negative],
    }


def save_family(database: Path, family_id="mail", definition=r"[A-Za-z]+", evidence=None, constraints=None):
    storage.save_grok("WORD", definition, "test pattern", ["alpha"] if definition == r"[A-Za-z]+" else ["123"], ["123"] if definition == r"[A-Za-z]+" else ["alpha"])
    storage.save_family(
        family_id,
        1,
        [pattern(definition=definition)],
        [{"name": "message", "source": "raw", "pattern": "%{WORD:value}"}],
        [{"name": "value", "category": "dynamic", "type": "string", "required": True, "source": "$.value"}],
        evidence or ["alpha"],
        {
            "summary": f"{family_id} summary",
            "event_semantics": "test event",
            "envelope_and_payload": "raw payload",
            "dispatch": "value",
            "applicability": "matching RAW",
            "exclusions": "non-matching RAW",
        },
        {
            "summary": "worker parser",
            "input_contract": "raw input",
            "layering": "single layer",
            "output_contract": "value capture",
            "revision_reason": "worker candidate",
            "regression_and_limitations": "test evidence",
        },
        constraints or [],
    )


def test_diagnosis_group_falls_back_to_drain_without_structural_match(monkeypatch):
    monkeypatch.setattr(coordinated_corpus.corpus, "matching_parsers", lambda *args, **kwargs: [])
    monkeypatch.setattr(coordinated_corpus.dag_adapter, "diagnose", lambda raw: {
        "status": "failed",
        "bundle_id": "unrelated@1",
        "depth": 0,
        "failed_node": {"node_id": "envelope"},
        "input_path": "$raw",
        "input_value": raw,
        "attempts": [{"captures": {}, "matched": ""}],
    })
    monkeypatch.setattr(coordinated_corpus.pipeline, "probe_format", lambda raw: {"candidates": []})
    lines = [
        {"line": 1, "raw": "<20>Jul 24 host IMAP-1 failed"},
        {"line": 2, "raw": "<20>Jul 24 host IMAP-2 failed"},
    ]

    groups = coordinated_corpus.plan_groups(lines)

    assert groups
    assert all(group["key"]["family"] == "unmatched" for group in groups)
    assert all(group["key"]["family"] != "unrelated" for group in groups)


def test_structural_fingerprint_preserves_anchors_and_groups_value_variants():
    assert coordinated_corpus.structural_fingerprint("A:alpha") == "W:W"
    assert coordinated_corpus.structural_fingerprint("A:alpha-beta") == "W:W"
    assert coordinated_corpus.structural_fingerprint("<34>alpha") != coordinated_corpus.structural_fingerprint("<34>192.0.2.1")
    first = coordinated_corpus.structural_fingerprint(
        "<132>Feb 12 2023 13:00:30 host : %ASA-4-106100: denied tcp Outside/131.9.85.43(14015)"
    )
    second = coordinated_corpus.structural_fingerprint(
        "<132>Feb 12 2023 13:00:30 host : %ASA-4-106023: denied tcp Outside/131.9.85.43(14015)"
    )
    assert "%ASA-4-106100" in first
    assert "%ASA-4-106023" in second
    assert first != second


def test_diagnosis_group_uses_family_only_with_real_match(monkeypatch):
    monkeypatch.setattr(coordinated_corpus.dag_adapter, "diagnose", lambda raw: {
        "status": "failed",
        "bundle_id": "closest@3",
        "depth": 1,
        "failed_node": {"node_id": "payload"},
        "input_path": "message",
        "input_value": "payload",
        "attempts": [{"captures": {"pri": "20"}, "matched": "<20>"}],
    })
    monkeypatch.setattr(coordinated_corpus.pipeline, "probe_format", lambda raw: {
        "candidates": [{"format": "kv"}],
    })

    key, _ = coordinated_corpus.diagnostic_key("raw")

    assert key == {
        "family": "closest",
        "failed_node": "payload",
        "input_path": "message",
        "codecs": ["kv"],
        "signature": "W",
    }


def test_regroup_pending_replans_only_unstarted_lines(monkeypatch):
    groups = [
        {"group_id": "merged", "status": "merged", "attempt": 1, "lines": [{"line": 1}]},
        {"group_id": "running", "status": "researching", "attempt": 1, "lines": [{"line": 2}]},
        {"group_id": "pending", "status": "pending", "attempt": 0, "lines": [{"line": 3}]},
    ]
    monkeypatch.setattr(coordinated_corpus, "plan_groups", lambda lines, samples: [{
        "group_id": "replanned",
        "status": "pending",
        "attempt": 0,
        "lines": lines,
    }])

    result = coordinated_corpus.regroup_pending(groups, [], 5)

    assert [group["group_id"] for group in result] == ["merged", "running", "replanned"]
    assert result[-1]["lines"] == [{"line": 3}]


def test_merge_reuses_identical_grok_and_saves_candidate(tmp_path, monkeypatch):
    worker = tmp_path / "worker.db"
    monkeypatch.setenv("RESEARCH_DB", str(worker))
    save_family(worker)
    monkeypatch.setenv("RESEARCH_DB", str(tmp_path / "global.db"))
    storage.save_grok("WORD", r"[A-Za-z]+", "global pattern", ["alpha"], ["123"])

    report = coordinated_corpus.merge_candidate(worker, "group-1")

    assert report["revisions"] == [{
        "family_id": "mail",
        "worker_revision": 1,
        "revision": 1,
        "status": "saved",
    }]
    assert report["grok"]["reused"] == ["WORD"]
    assert storage.get_family("mail", 1)["ok"] is True


def test_merge_assigns_global_revision_and_immutable_grok_name(tmp_path, monkeypatch):
    global_database = tmp_path / "global.db"
    monkeypatch.setenv("RESEARCH_DB", str(global_database))
    save_family(global_database)
    worker = tmp_path / "worker.db"
    monkeypatch.setenv("RESEARCH_DB", str(worker))
    save_family(worker, definition=r"[0-9]+", evidence=["123"])
    monkeypatch.setenv("RESEARCH_DB", str(global_database))

    report = coordinated_corpus.merge_candidate(worker, "group-2")

    assert report["revisions"][0]["revision"] == 2
    assert report["revisions"][0]["status"] == "saved"
    assert report["grok"]["renamed"]["WORD"].startswith("WORD__")
    assert storage.get_family("mail", 2)["family"]["evidence"] == ["123"]


def test_merge_retries_transient_error_without_new_research(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(coordinated_corpus.time, "sleep", lambda seconds: None)

    def merge(database, group_id, feedback_after_id):
        calls.append((database, group_id))
        if len(calls) == 1:
            raise RuntimeError("InternalServerError: Error code: 503 - ERROR_05003")
        return {"revisions": [], "feedback": 0}

    monkeypatch.setattr(coordinated_corpus, "merge_candidate", merge)
    group = {"group_id": "transient", "feedback_after_id": 0}

    result = coordinated_corpus.merge_with_retries(tmp_path / "worker.db", group)

    assert result["feedback"] == 0
    assert len(calls) == 2
    assert group["merge_retry"] == 1
    assert coordinated_corpus.transient_error("InternalServerError: Error code: 503") is True
    assert coordinated_corpus.transient_error("cross_family_overlap") is False


def test_verified_merge_rolls_back_global_ambiguity(monkeypatch, tmp_path):
    database = tmp_path / "global.db"
    monkeypatch.setenv("RESEARCH_DB", str(database))
    storage.list_grok()
    monkeypatch.setattr(coordinated_corpus, "merge_with_retries", lambda database, group: {"revisions": []})
    monkeypatch.setattr(coordinated_corpus.corpus, "matching_parsers", lambda raw, dispatch="dag": [
        {"family_id": "one", "revision": 1},
        {"family_id": "two", "revision": 1},
    ])
    group = {"group_id": "ambiguous", "feedback_after_id": 0}

    with pytest.raises(ValueError, match="ambiguous_global_dispatch"):
        coordinated_corpus.merge_verified_candidate(database, tmp_path / "worker.db", group, ["alpha"])

    assert storage.list_parser_revisions() == []
    assert not database.with_suffix(".merge-backup.db").exists()


def test_candidate_metrics_are_added_only_once_per_attempt():
    group = {"attempt": 2, "metrics": coordinated_corpus.empty_metrics()}
    candidate = {"attempt": 2, "metrics": {
        "model_calls": 3,
        "input_tokens": 100,
        "output_tokens": 20,
        "total_tokens": 120,
    }}

    coordinated_corpus.add_candidate_metrics(group, candidate)
    coordinated_corpus.add_candidate_metrics(group, candidate)

    assert group["metrics"]["total_tokens"] == 120
    assert group["metrics"]["model_calls"] == 3
    assert group["_metrics_attempts"] == [2]


def test_merge_uses_same_family_for_shared_dispatch_identity(tmp_path, monkeypatch):
    constraints = [{"field": "msg_id", "equals": "106023", "description": "stable message id"}]
    global_database = tmp_path / "global.db"
    monkeypatch.setenv("RESEARCH_DB", str(global_database))
    save_family(global_database, family_id="asa_original", constraints=constraints)
    worker = tmp_path / "worker.db"
    monkeypatch.setenv("RESEARCH_DB", str(worker))
    save_family(worker, family_id="asa_variant", definition=r"[0-9]+", evidence=["123"], constraints=constraints)
    monkeypatch.setenv("RESEARCH_DB", str(global_database))

    report = coordinated_corpus.merge_candidate(worker, "group-identity")

    assert report["revisions"] == [{
        "family_id": "asa_original",
        "worker_revision": 1,
        "revision": 2,
        "status": "saved",
    }]
    assert storage.get_family("asa_original", 2)["family"]["evidence"] == ["123"]


def test_group_worker_replays_isolated_registry_without_model(tmp_path, monkeypatch):
    worker_database = tmp_path / "worker.db"
    monkeypatch.setenv("RESEARCH_DB", str(worker_database))
    save_family(worker_database, evidence=["alpha", "beta"])
    job_path = tmp_path / "job.json"
    candidate_path = tmp_path / "candidate.json"
    job = {
        "group_id": "covered-group",
        "attempt": 1,
        "database": str(worker_database),
        "status_path": str(tmp_path / "status.json"),
        "candidate_path": str(candidate_path),
        "progress": str(tmp_path / "worker.progress.jsonl"),
        "lines": [{"line": 1, "raw": "alpha"}, {"line": 2, "raw": "beta"}],
        "representative_lines": [1],
    }
    job_path.write_text(json.dumps(job), encoding="utf-8")
    monkeypatch.setattr(group_worker.agent, "make_agent", lambda: object())
    monkeypatch.setattr("sys.argv", ["group_worker.py", "--job", str(job_path)])

    group_worker.main()

    candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
    assert candidate["status"] == "candidate"
    assert candidate["metrics"]["model_calls"] == 0
    assert candidate["uncovered_lines"] == []


def test_coordinator_without_uncovered_writes_acceptance_and_manifest(tmp_path, monkeypatch):
    database = tmp_path / "global.db"
    monkeypatch.setenv("RESEARCH_DB", str(database))
    save_family(database, evidence=["alpha", "beta"])
    source = tmp_path / "corpus.log"
    source.write_text("alpha\nbeta\n", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["coordinated_corpus.py", "--workers", "1", str(source)])

    coordinated_corpus.main()

    summary = json.loads(database.with_suffix(".coordinator-summary.json").read_text(encoding="utf-8"))
    manifest = json.loads(database.with_suffix(".jobs").joinpath("manifest.json").read_text(encoding="utf-8"))
    assert summary["ok"] is True
    assert summary["total_lines"] == 2
    assert summary["model_calls"] == 0
    assert summary["groups"] == []
    assert manifest["status"] == "completed"


def test_merge_imports_only_patterns_from_preferred_revisions(tmp_path, monkeypatch):
    worker = tmp_path / "worker.db"
    monkeypatch.setenv("RESEARCH_DB", str(worker))
    save_family(worker)
    assert storage.save_grok("UNUSED", r"[0-9]+", "unused", ["123"], ["alpha"])["ok"]
    monkeypatch.setenv("RESEARCH_DB", str(tmp_path / "global.db"))

    coordinated_corpus.merge_candidate(worker, "group-prune")

    assert [item["name"] for item in storage.list_grok()] == ["WORD"]


def test_merge_reuses_existing_revision_with_equivalent_execution(tmp_path, monkeypatch):
    constraints = [{"field": "msg_id", "equals": "106023", "description": "stable message id"}]
    global_database = tmp_path / "global.db"
    monkeypatch.setenv("RESEARCH_DB", str(global_database))
    save_family(global_database, family_id="asa_original", constraints=constraints)
    worker = tmp_path / "worker.db"
    monkeypatch.setenv("RESEARCH_DB", str(worker))
    save_family(worker, family_id="asa_variant", constraints=constraints)
    worker_family = storage.get_family("asa_variant", 1)["family"]
    worker_family["patterns"][0]["definition"] = r"(?:[A-Za-z]+)"
    with storage.db_connect() as connection:
        connection.execute("UPDATE grok_patterns SET definition = ? WHERE name = 'WORD'", (r"(?:[A-Za-z]+)",))
        connection.execute(
            "UPDATE parser_families SET patterns_json = ? WHERE family_id = ? AND revision = 1",
            (json.dumps(worker_family["patterns"]), "asa_variant"),
        )
    monkeypatch.setenv("RESEARCH_DB", str(global_database))

    report = coordinated_corpus.merge_candidate(worker, "group-equivalent")

    assert report["revisions"] == [{
        "family_id": "asa_original",
        "worker_revision": 1,
        "revision": 1,
        "status": "reused",
    }]
    assert storage.list_parser_revisions() == [{
        "family_id": "asa_original",
        "revision": 1,
        "target": "research",
    }]
    assert [item["name"] for item in storage.list_grok()] == ["WORD"]


def test_disjoint_cover_minimizes_shared_grok_before_revision_count():
    shared = {"name": "WORD", "definition": r"[A-Za-z]+"}
    broad = {
        "family_id": "broad",
        "patterns": [shared, {"name": "TAIL", "definition": r".+"}],
        "constraints": [],
    }
    first = {"family_id": "first", "patterns": [shared], "constraints": []}
    second = {"family_id": "second", "patterns": [shared], "constraints": []}

    selected = coordinated_corpus.disjoint_cover([
        (broad, {1, 2}),
        (first, {1}),
        (second, {2}),
    ])

    assert [family["family_id"] for family, _ in selected] == ["first", "second"]
