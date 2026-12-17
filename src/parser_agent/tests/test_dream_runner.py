"""Autonomous Dream scheduler, persistence and retention contracts."""
import json
from pathlib import Path
from uuid import uuid4

from parser_agent.entrypoints import dream_runner
from parser_agent.storage import dream_artifacts, dream_runs
from parser_agent.storage.db import Session, advisory_unlock, try_advisory_lock
from tests.characterization_support import characterization_snapshot


def snapshot_with_three_parsers():
    snapshot = characterization_snapshot()
    template = next(item for item in snapshot.parsers if item.parser_id == "test.literal")
    third = template.model_copy(update={"parser_id": "test.literal.third"})
    return snapshot.model_copy(update={"parsers": [*snapshot.parsers, third]})


def test_review_runs_only_after_threshold_and_advances_baseline(postgres_registry, monkeypatch):
    current = {"snapshot": characterization_snapshot()}
    monkeypatch.setattr(dream_runner.runtime, "load_active", lambda: current["snapshot"])
    calls = []

    def fake_run_once(mode, trigger, raws, options):
        run_id = uuid4().hex
        calls.append((mode, run_id))
        with postgres_registry.session_scope() as session:
            dream_runs.create_run(
                session, run_id,
                trigger=trigger, mode=mode, base_release=1, parser_ids=[], evidence=[], options=options,
                trace_path=f"tmp/dream_runs/{run_id}/dream.trace.jsonl",
            )
            dream_runs.update_run(session, run_id, status="succeeded", report={}, metrics={})
        return True, {"dream_run_id": run_id, "mode": mode, "ok": True, "report": {}, "trace_path": "unused"}

    monkeypatch.setattr(dream_runner, "_run_once", fake_run_once)
    idle = dream_runner.maybe_run(trigger="pytest")
    assert idle["due"] is False and idle["runs"] == []

    current["snapshot"] = snapshot_with_three_parsers()
    due = dream_runner.maybe_run(trigger="pytest")
    assert due["due"] is True and calls == [("review", calls[0][1])]
    baseline = dream_runner._read_baseline("review")
    assert len(baseline["parser_ids"]) == 3

    idle = dream_runner.maybe_run(trigger="pytest")
    assert idle["due"] is False
    forced = dream_runner.maybe_run(trigger="pytest", force=True)
    assert forced["due"] is True and len(calls) == 2


def test_real_review_persists_gzip_trace(postgres_registry, tmp_path, monkeypatch):
    monkeypatch.setattr(dream_runner, "_commit_sha", lambda: "test-commit")
    monkeypatch.setattr(dream_runner.runtime, "load_active", lambda: characterization_snapshot())
    monkeypatch.setattr(dream_runner.runtime, "run_dream", lambda request, raws: {
        "release": 1,
        "read_only": True,
        "can_apply": False,
        "summary": {"candidates": 0},
        "candidates": [],
    })

    ok, run = dream_runner._run_once("review", "pytest", [], {})
    assert ok is True
    stored = postgres_registry.get_dream_run(run["dream_run_id"])
    assert stored["status"] == "succeeded"
    artifact = postgres_registry.get_dream_artifact(run["dream_run_id"], "dream_trace")
    assert artifact["content_encoding"] == "gzip+base64"
    assert '"event": "dream_end"' in artifact["content"]
    assert postgres_registry.get_dream_artifact(run["dream_run_id"], "analysis") is not None
    manifest = json.loads((Path("tmp/dream_runs") / run["dream_run_id"] / "manifest.json").read_text())
    assert isinstance(manifest["worktree_dirty"], bool)
    assert manifest["source_snapshot_sha256"]
    assert manifest["system_prompt_sha256"] and manifest["observation_template_sha256"]
    assert postgres_registry.get_dream_artifact(run["dream_run_id"], "tools_schema") is not None


def test_dead_letter_after_attempts_are_exhausted(postgres_registry, monkeypatch):
    attempts = []

    def fail_once(mode, trigger, raws, options):
        run_id = uuid4().hex
        attempts.append(run_id)
        with postgres_registry.session_scope() as session:
            dream_runs.create_run(
                session, run_id,
                trigger=trigger, mode=mode, base_release=1, parser_ids=[], evidence=[], options=options,
                trace_path=f"tmp/dream_runs/{run_id}/dream.trace.jsonl",
            )
            dream_runs.update_run(session, run_id, status="failed", report={"ok": False}, metrics={})
        return False, {"dream_run_id": run_id, "mode": mode, "ok": False, "report": {"ok": False}, "trace_path": "unused"}

    monkeypatch.setattr(dream_runner, "_run_once", fail_once)
    result = dream_runner._execute_with_retries("apply", "pytest", [], max_attempts=2)
    assert result["status"] == "dead_letter" and len(attempts) == 2
    assert result["backoff_seconds"] == 60 and result["next_retry_at"]
    assert dream_runner._retry_allowed(dream_runner.utc_datetime()) is False
    assert postgres_registry.get_dream_run(attempts[-1])["status"] == "dead_letter"


def test_interrupted_lease_recovery(postgres_registry):
    run_id = uuid4().hex
    with postgres_registry.session_scope() as session:
        dream_runs.create_run(
            session, run_id,
            trigger="pytest", mode="review", base_release=1, parser_ids=[], evidence=[], options={},
            trace_path="unused",
        )
        dream_runs.update_run(session, run_id, status="running", report={}, metrics={})
    recovered = dream_runner.recover_interrupted_runs(stale_after_seconds=0)
    assert run_id in recovered["interrupted"]
    assert postgres_registry.get_dream_run(run_id)["status"] == "interrupted"


def test_advisory_lock_prevents_second_worker(postgres_registry):
    first = Session(postgres_registry.engine())
    second = Session(postgres_registry.engine())
    name = "test-dream-lock"
    try:
        assert try_advisory_lock(first, name) is True
        assert try_advisory_lock(second, name) is False
        advisory_unlock(first, name)
        assert try_advisory_lock(second, name) is True
    finally:
        advisory_unlock(first, name)
        advisory_unlock(second, name)
        first.close()
        second.close()


def test_artifact_retention_keeps_five_of_each_and_pinned(postgres_registry, tmp_path):
    payload = tmp_path / "artifact.jsonl"
    payload.write_text('{"ok": true}\n', encoding="utf-8")

    def make_run(status, pinned=False):
        run_id = uuid4().hex
        with postgres_registry.session_scope() as session:
            dream_runs.create_run(
                session, run_id,
                trigger="pytest", mode="review", base_release=1, parser_ids=[], evidence=[],
                options={"pinned": pinned}, trace_path=str(payload),
            )
            dream_runs.update_run(session, run_id, status=status, report={}, metrics={})
            dream_artifacts.put_artifact(session, run_id, "dream_trace", payload)
        return run_id

    successful = [make_run("succeeded") for _ in range(6)]
    failed = [make_run("dead_letter") for _ in range(6)]
    pinned = make_run("succeeded", pinned=True)
    with postgres_registry.session_scope() as session:
        result = dream_artifacts.prune_artifacts(session, per_status=5)
    assert result["deleted"] == 2
    remaining = [
        run_id for run_id in successful + failed
        if postgres_registry.get_dream_artifact(run_id, "dream_trace") is not None
    ]
    assert len(remaining) == 10
    assert postgres_registry.get_dream_artifact(pinned, "dream_trace") is not None
    assert result["kept_runs"] == 11
