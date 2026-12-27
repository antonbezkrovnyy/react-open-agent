"""Durable normalization Dream scheduling, provenance, retry and retention contracts."""
from datetime import timedelta
import json
from uuid import uuid4

from normalization_agent.entrypoints import dream_runner
from normalization_agent.services.runtime import RuntimeNormalization, get_dream_artifact, get_dream_run
from normalization_agent.storage import dream_artifacts, dream_runs
from normalization_agent.storage.db import session_scope, utc_datetime
from normalization_agent.storage.models import NormalizationDreamRunRecord
from tests.test_normalization import runtime_snapshot


def _service(snapshot=None):
    parser_snapshot, current = runtime_snapshot()
    return RuntimeNormalization(parser_snapshot, snapshot or current)


def _fake_terminal_run(status):
    def run_once(mode, task_key, trigger, options, *, lease_seconds=3600):
        run_id = str(uuid4())
        terminal_status = (
            "dead_letter" if status == "failed" and options.get("attempt", 1) >= options.get("max_attempts", 2)
            else status
        )
        trace_path = f"tmp/normalization_dream_runs/{run_id}/dream.trace.jsonl"
        manifest = {"dream_run_id": run_id, "options": options}
        with session_scope() as session:
            dream_runs.create_run(
                session,
                run_id,
                task_key=task_key,
                trigger=trigger,
                mode=mode,
                base_release=1,
                parser_release=0,
                options=options,
                manifest=manifest,
                trace_path=trace_path,
            )
            stored = dream_runs.update_run(
                session,
                run_id,
                status=terminal_status,
                report={"ok": terminal_status == "succeeded"},
                manifest=manifest,
                metrics={},
            )
        return terminal_status == "succeeded", stored

    return run_once


def test_review_baseline_tracks_behavior_not_localization(postgres_registry, monkeypatch):
    current = {"snapshot": runtime_snapshot()[1]}
    monkeypatch.setattr(
        dream_runner,
        "runtime_class_for_mode",
        lambda *a, **k: lambda: _service(current["snapshot"]),
    )
    monkeypatch.setattr(dream_runner, "_run_once", _fake_terminal_run("succeeded"))

    first = dream_runner.maybe_run(trigger="pytest")
    assert first["due"] is True and first["runs"][0]["status"] == "succeeded"
    assert dream_runner.maybe_run(trigger="pytest")["due"] is False

    snapshot = current["snapshot"]
    current["snapshot"] = snapshot.model_copy(update={
        "normalization_fields": [
            field.model_copy(update={"description": "English-only localization edit"})
            for field in snapshot.normalization_fields
        ],
    })
    assert dream_runner.maybe_run(trigger="pytest")["due"] is False

    profile = current["snapshot"].normalization_profiles[0]
    current["snapshot"] = current["snapshot"].model_copy(update={
        "normalization_profiles": [
            *current["snapshot"].normalization_profiles,
            profile.model_copy(update={"parser_id": "test.other"}),
        ],
    })
    due = dream_runner.maybe_run(trigger="pytest")
    assert due["due"] is True
    assert due["new_review_profiles"] == ["test.other"]


def test_failed_run_does_not_advance_apply_baseline(postgres_registry, monkeypatch):
    monkeypatch.setattr(dream_runner, "runtime_class_for_mode", lambda *a, **k: lambda: _service())
    monkeypatch.setattr(dream_runner, "_run_once", _fake_terminal_run("failed"))
    before = dream_runner._read_baseline("apply")
    result = dream_runner.maybe_run(trigger="pytest", apply=True, max_attempts=1, force=True)
    assert result["ok"] is False
    assert result["runs"][-1]["status"] == "dead_letter"
    assert dream_runner._read_baseline("apply") == before


def test_real_review_persists_manifest_schemas_and_gzip_trace(postgres_registry, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(dream_runner, "runtime_class_for_mode", lambda *a, **k: lambda: _service())
    monkeypatch.setattr(dream_runner, "_commit_sha", lambda: "test-commit")
    monkeypatch.setattr(dream_runner, "_source_provenance", lambda: {
        "worktree_dirty": True,
        "source_snapshot_sha256": "source-hash",
        "system_prompt_sha256": "system-hash",
        "observation_template_sha256": "observation-hash",
    })
    monkeypatch.setattr(dream_runner, "run_dream", lambda *args, **kwargs: {
        "release": 1,
        "read_only": True,
        "can_apply": False,
        "summary": {"candidates": 0},
        "candidates": [],
    })

    ok, run = dream_runner._run_once("review", "task", "pytest", {"pinned": True})
    assert ok is True
    stored = get_dream_run(run["dream_run_id"])
    assert stored["id"] > 0 and stored["status"] == "succeeded"
    artifact = get_dream_artifact(run["dream_run_id"], "dream_trace")
    assert artifact["content_encoding"] == "gzip+base64"
    assert artifact["bytes"] > 0 and artifact["sha256"]
    assert '"event": "dream_end"' in artifact["content"]
    assert get_dream_artifact(run["dream_run_id"], "analysis") is not None
    schemas = json.loads(get_dream_artifact(run["dream_run_id"], "tools_schema")["content"])
    assert schemas and {item["name"] for item in schemas} >= {"inspect_parser", "submit"}
    manifest = json.loads(get_dream_artifact(run["dream_run_id"], "manifest")["content"])
    assert manifest["code_commit"] == "test-commit"
    assert manifest["worktree_dirty"] is True
    assert manifest["source_snapshot_sha256"] == "source-hash"
    assert manifest["system_prompt_sha256"] == "system-hash"
    assert manifest["observation_template_sha256"] == "observation-hash"
    assert manifest["tool_schema_sha256"]


def test_review_rejects_apply_capable_report(postgres_registry, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(dream_runner, "runtime_class_for_mode", lambda *a, **k: lambda: _service())
    monkeypatch.setattr(dream_runner, "run_dream", lambda *args, **kwargs: {
        "release": 1,
        "read_only": False,
        "can_apply": True,
        "summary": {"candidates": 0},
        "candidates": [],
    })

    ok, run = dream_runner._run_once("review", "task", "pytest", {"pinned": True})

    assert ok is False
    assert run["error"] == "normalization_dream_review_invalid"
    assert run["status"] == "failed"


def test_retry_chain_has_stable_task_backoff_and_dead_letter(postgres_registry, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    attempts = []

    def fail_once(mode, task_key, trigger, options, *, lease_seconds=3600):
        run_id = str(uuid4())
        attempts.append(run_id)
        terminal = options.get("attempt", 1) >= options.get("max_attempts", 2)
        retry_at = None if terminal else utc_datetime() + timedelta(seconds=60)
        options = {
            **options,
            "backoff_seconds": 0 if terminal else 60,
            "next_retry_at": retry_at.isoformat() if retry_at else None,
        }
        with session_scope() as session:
            dream_runs.create_run(
                session,
                run_id,
                task_key=task_key,
                trigger=trigger,
                mode=mode,
                base_release=1,
                parser_release=0,
                options=options,
                manifest={"options": options},
                trace_path="unused",
            )
            stored = dream_runs.update_run(
                session,
                run_id,
                status="dead_letter" if terminal else "failed",
                report={"ok": False},
                manifest={"options": options},
                error="normalization_dream_application_failed",
                options=options,
                next_retry_at=retry_at,
            )
        return False, stored

    monkeypatch.setattr(dream_runner, "_run_once", fail_once)
    first = dream_runner._execute_with_retries("apply", "stable-task", "pytest", max_attempts=2)
    assert first["status"] == "failed" and len(attempts) == 1
    assert first["options"]["backoff_seconds"] == 60
    assert dream_runner._retry_allowed("stable-task", "apply", utc_datetime()) is False

    # Simulate a later scheduling pass after the persisted retry delay. There is
    # no hidden immediate second attempt inside _execute_with_retries.
    with session_scope() as session:
        record = session.query(NormalizationDreamRunRecord).filter_by(dream_run_id=attempts[0]).one()
        record.next_retry_at = utc_datetime() - timedelta(seconds=1)
    assert dream_runner._retry_allowed("stable-task", "apply", utc_datetime()) is True
    result = dream_runner._execute_with_retries("apply", "stable-task", "pytest", max_attempts=2)
    assert result["status"] == "dead_letter" and len(attempts) == 2
    assert result["task_key"] == "stable-task"
    assert result["retry_of"] == attempts[0]
    assert result["options"]["attempt"] == 2
    assert result["next_retry_at"] is None
    assert dream_runner._retry_allowed("stable-task", "apply", utc_datetime()) is False
    assert get_dream_run(attempts[0])["status"] == "failed"
    assert get_dream_run(attempts[0])["next_retry_at"]


def test_interrupted_run_recovers_by_lease(postgres_registry):
    run_id = str(uuid4())
    with session_scope() as session:
        dream_runs.create_run(
            session,
            run_id,
            task_key="lease-task",
            trigger="pytest",
            mode="review",
            base_release=1,
            parser_release=0,
            options={},
            manifest={},
            trace_path="unused",
        )
        dream_runs.update_run(
            session,
            run_id,
            status="running",
            report={},
            lease_expires_at=utc_datetime() - timedelta(seconds=1),
        )
    recovered = dream_runner.recover_interrupted_runs(stale_after_seconds=0)
    assert run_id in recovered["interrupted"]
    stored = get_dream_run(run_id)
    assert stored["status"] == "interrupted"
    assert stored["error"] == "normalization_dream_lease_expired"


def test_artifact_retention_keeps_five_plus_five_and_pinned(postgres_registry, tmp_path):
    payload = tmp_path / "artifact.jsonl"
    payload.write_text('{"ok": true}\n', encoding="utf-8")

    def make_run(status, pinned=False):
        run_id = str(uuid4())
        with session_scope() as session:
            dream_runs.create_run(
                session,
                run_id,
                task_key=f"retention:{run_id}",
                trigger="pytest",
                mode="review",
                base_release=1,
                parser_release=0,
                options={"pinned": pinned},
                manifest={},
                trace_path=str(payload),
            )
            dream_runs.update_run(session, run_id, status=status, report={})
            dream_artifacts.put_artifact(session, run_id, "dream_trace", payload)
        return run_id

    successful = [make_run("succeeded") for _ in range(6)]
    failed = [make_run("dead_letter") for _ in range(6)]
    pinned = make_run("succeeded", pinned=True)
    with session_scope() as session:
        result = dream_artifacts.prune_artifacts(session, per_status=5)
    assert result["deleted"] == 2
    remaining = [
        run_id for run_id in successful + failed
        if get_dream_artifact(run_id, "dream_trace") is not None
    ]
    assert len(remaining) == 10
    assert get_dream_artifact(pinned, "dream_trace") is not None
    assert result["kept_runs"] == 11
    assert all(get_dream_run(run_id) is not None for run_id in successful + failed)
