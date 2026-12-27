"""Isolated PostgreSQL regressions for Dream leases, retention and provenance."""
import base64
from datetime import datetime, timedelta
import gzip
import hashlib
import json
from uuid import uuid4

import pytest
from sqlalchemy import select

from normalization_agent.agent import dream as agent_dream
from normalization_agent.entrypoints import dream_runner
from normalization_agent.services.runtime import RuntimeNormalization
from normalization_agent.storage import dream_artifacts, dream_runs
from normalization_agent.storage.db import as_utc_datetime, session_scope, utc_datetime
from normalization_agent.storage.feedback import report_feedback
from normalization_agent.storage.models import NormalizationDreamArtifactRecord, NormalizationDreamRunRecord
from tests.durable_support import postgres_registry
from tests.test_normalization import runtime_snapshot


def _service():
    parser, snapshot = runtime_snapshot()
    return RuntimeNormalization(parser, snapshot)


def _create_run(status="succeeded", *, created_at=None, finished_at=None, artifact_path=None):
    run_id = str(uuid4())
    with session_scope() as session:
        created = dream_runs.create_run(
            session, run_id, task_key=f"task:{run_id}", trigger="pytest", mode="review",
            base_release=1, parser_release=0, options={}, manifest={}, trace_path=str(artifact_path or ""),
        )
        dream_runs.start_run(session, run_id, created["lease_owner"], lease_seconds=60)
        stored = dream_runs.finish_run(
            session, run_id, created["lease_owner"], status=status, report={}, manifest={}, metrics={},
            error=None, options={},
        )
        record = session.get(NormalizationDreamRunRecord, stored["id"])
        if created_at is not None:
            record.created_at = created_at
        record.finished_at = finished_at
        if artifact_path is not None:
            dream_artifacts.put_artifact(session, run_id, "dream_trace", artifact_path)
    return run_id


def test_retention_coalesces_legacy_null_finished_and_new_runs(tmp_path, monkeypatch):
    with postgres_registry(tmp_path, monkeypatch):
        payload = tmp_path / "trace.jsonl"
        payload.write_text('{"ok":true}\n', encoding="utf-8")
        now = utc_datetime()
        old = _create_run(created_at=now - timedelta(hours=3), finished_at=now - timedelta(hours=3), artifact_path=payload)
        new = _create_run(created_at=now - timedelta(hours=2), finished_at=now - timedelta(hours=2), artifact_path=payload)
        legacy = _create_run(created_at=now - timedelta(hours=1), finished_at=None, artifact_path=payload)
        with session_scope() as session:
            result = dream_artifacts.prune_artifacts(session, per_status=2)
            assert result["deleted"] == 1
            assert dream_artifacts.get_artifact(session, old, "dream_trace") is None
            assert dream_artifacts.get_artifact(session, new, "dream_trace") is not None
            assert dream_artifacts.get_artifact(session, legacy, "dream_trace") is not None


def test_expired_owner_cannot_finish_and_interrupted_artifacts_are_finalized(tmp_path, monkeypatch):
    with postgres_registry(tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        run_id = str(uuid4())
        with session_scope() as session:
            run = dream_runs.create_run(
                session, run_id, task_key="lease", trigger="pytest", mode="review",
                base_release=1, parser_release=0, options={"attempt": 1}, manifest={},
                trace_path=f"tmp/normalization_dream_runs/{run_id}/dream.trace.jsonl",
            )
            owner = run["lease_owner"]
            dream_runs.start_run(session, run_id, owner, lease_seconds=60)
            dream_runs.update_run(
                session, run_id, status="running", report={}, lease_owner=owner,
                lease_expires_at=utc_datetime() - timedelta(seconds=1),
            )
        recovered = dream_runner.recover_interrupted_runs()
        assert recovered["interrupted"] == [run_id]
        with session_scope() as session:
            assert dream_runs.finish_run(
                session, run_id, owner, status="succeeded", report={}, manifest={}, metrics={},
                error=None, options={},
            ) is None
            stored = dream_runs.get_run(session, run_id)
            assert stored["status"] == "interrupted"
            artifact = dream_artifacts.get_artifact(session, run_id, "manifest")
            assert json.loads(artifact["content"])["status"] == "interrupted"


def test_setup_exception_is_terminal_and_artifact_persisted(tmp_path, monkeypatch):
    with postgres_registry(tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(dream_runner, "runtime_class_for_mode", lambda *a, **k: lambda: _service())
        monkeypatch.setattr(dream_runner, "_source_provenance", lambda: {
            "code_commit": "commit", "worktree_dirty": None, "source_snapshot_sha256": "source",
            "system_prompt_sha256": "system", "observation_template_sha256": "observation",
        })
        monkeypatch.setattr(dream_runner, "run_dream", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("boom")))
        ok, run = dream_runner._run_once("review", "setup", "pytest", {"attempt": 1, "max_attempts": 2})
        assert ok is False
        assert run["status"] == "failed"
        with session_scope() as session:
            artifact = dream_artifacts.get_artifact(session, run["dream_run_id"], "analysis")
            assert "boom" in artifact["content"]


def test_success_baseline_excludes_inputs_arriving_during_run(tmp_path, monkeypatch):
    with postgres_registry(tmp_path, monkeypatch):
        monkeypatch.setattr(dream_runner, "runtime_class_for_mode", lambda *a, **k: lambda: _service())

        def succeed_with_concurrent_feedback(*args, **kwargs):
            report_feedback("unsupported_transform", "arrived during dream")
            return {"status": "succeeded"}

        monkeypatch.setattr(dream_runner, "_execute_with_retries", succeed_with_concurrent_feedback)
        result = dream_runner._maybe_run_unlocked(trigger="pytest")
        assert result["ok"] is True
        baseline = dream_runner._read_baseline("review")
        assert baseline["feedback"] == {}
        current = dream_runner._current_state(_service())
        evaluation = dream_runner._due("review", baseline, current, threshold=1, max_age_seconds=86400, now=utc_datetime())
        assert evaluation["due"] is True
        assert evaluation["inputs_since_last_run"] == 1


def test_naive_created_at_is_aware_utc(tmp_path, monkeypatch):
    with postgres_registry(tmp_path, monkeypatch):
        run_id = str(uuid4())
        with session_scope() as session:
            session.add(NormalizationDreamRunRecord(
                dream_run_id=run_id, task_key="naive", applied=True, trigger="pytest", mode="apply",
                base_release=1, parser_release=0, status="succeeded", options={}, manifest={}, report={}, metrics={},
                trace_path="", created_at=datetime(2026, 1, 1, 12, 0, 0), finished_at=datetime(2026, 1, 1, 12, 1, 0),
            ))
        with session_scope() as session:
            stored = session.scalar(select(NormalizationDreamRunRecord).where(
                NormalizationDreamRunRecord.dream_run_id == run_id,
            ))
            value = as_utc_datetime(stored.created_at)
        assert value is not None and value.tzinfo is not None
        assert value.utcoffset().total_seconds() == 0


@pytest.mark.parametrize("corruption", ["encoding", "base64", "gzip", "utf8", "size", "hash"])
def test_artifact_decode_failures_use_catalog_code(tmp_path, monkeypatch, corruption):
    with postgres_registry(tmp_path, monkeypatch):
        payload = tmp_path / "artifact.json"
        payload.write_text("{}", encoding="utf-8")
        run_id = _create_run(artifact_path=payload)
        with session_scope() as session:
            record = session.get(NormalizationDreamArtifactRecord, (run_id, "dream_trace"))
            if corruption == "encoding":
                record.content_encoding = "plain"
            elif corruption == "base64":
                record.content = "not base64!"
            elif corruption == "gzip":
                record.content = base64.b64encode(b"not gzip").decode("ascii")
            elif corruption == "utf8":
                raw = b"\xff"
                record.content = base64.b64encode(gzip.compress(raw)).decode("ascii")
                record.bytes = len(raw)
                record.sha256 = hashlib.sha256(raw).hexdigest()
            elif corruption == "size":
                record.bytes += 1
            else:
                record.sha256 = "0" * 64
            with pytest.raises(RuntimeError, match="normalization_dream_artifact_corrupted"):
                dream_artifacts.get_artifact(session, run_id, "dream_trace")


def test_git_unavailable_has_unknown_dirty_state(monkeypatch):
    monkeypatch.setattr(dream_runner.subprocess, "check_output", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("no git")))
    provenance = dream_runner._source_provenance()
    assert provenance["worktree_dirty"] is None
    assert provenance["source_snapshot_sha256"]


def test_apply_fences_before_save_and_publication(tmp_path, monkeypatch):
    parser, snapshot = runtime_snapshot()
    calls = {"fence": 0, "save": 0, "publish": 0}

    def localized(candidate, model=None, **kwargs):
        fields = [field.model_copy(update={"description": "Русское описание"}) for field in candidate.normalization_fields]
        return candidate.model_copy(update={"normalization_fields": fields}), {"ok": True, "model_calls": 0}

    def fence():
        calls["fence"] += 1
        if calls["fence"] == 2:
            raise RuntimeError("normalization_dream_lease_expired")

    monkeypatch.setattr(agent_dream, "apply_localization", localized)
    monkeypatch.setattr(agent_dream, "save_draft", lambda *args, **kwargs: calls.__setitem__("save", calls["save"] + 1))
    monkeypatch.setattr(agent_dream, "publish_draft", lambda *args, **kwargs: calls.__setitem__("publish", calls["publish"] + 1))
    with pytest.raises(RuntimeError, match="normalization_dream_lease_expired"):
        agent_dream.run_dream(parser, snapshot, apply=True, lease_fence=fence)
    assert calls["save"] == 0
    assert calls["publish"] == 0
