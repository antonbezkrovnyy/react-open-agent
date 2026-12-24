"""Durable Native/MP Taxonomy Dream review, apply, artifact and lease contracts."""

from datetime import timedelta
import json
from uuid import uuid4

import pytest

from taxonomy_agent.entrypoints import dream_runner
from taxonomy_agent.services.dream import (
    execute_dream,
    get_dream_artifact,
    get_dream_run,
    list_dream_artifacts,
    list_dream_runs,
    review_registry,
)
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.storage import dream_runs
from taxonomy_agent.storage.db import session_scope, utc_datetime
from taxonomy_agent.storage.models import TaxonomyDreamArtifactRecord, TaxonomyDreamRunRecord


def test_real_review_due_baseline_and_verified_artifacts(taxonomy_service, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(dream_runner, "_source_provenance", lambda: {
        "code_commit": "test-commit", "worktree_dirty": True, "source_snapshot_sha256": "source-hash",
    })
    first = dream_runner.maybe_run(service=taxonomy_service, trigger="pytest")
    assert first["ok"] is True and first["due"] is True
    assert first["runs"][0]["status"] == "succeeded"
    assert dream_runner.maybe_run(service=taxonomy_service, trigger="pytest")["due"] is False
    run_id = first["runs"][0]["dream_run_id"]
    stored = get_dream_run(run_id)
    assert stored["manifest"]["code_commit"] == "test-commit"
    assert stored["report"]["read_only"] is True
    assert len(list_dream_runs("succeeded")) == 1
    assert {item["kind"] for item in list_dream_artifacts(run_id)} == {"manifest", "dream_trace", "analysis"}
    trace = get_dream_artifact(run_id, "dream_trace")
    assert trace["content_encoding"] == "gzip+base64"
    assert '"event": "dream_end"' in trace["content"]
    analysis = json.loads(get_dream_artifact(run_id, "analysis")["content"])
    assert analysis["can_apply"] is False


def test_failed_apply_does_not_advance_baseline(taxonomy_service, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(dream_runner, "_source_provenance", lambda: {})
    before = dream_runner._read_baseline("mp", "apply")

    def failed(service, *, apply=False, lease_fence=None):
        return {
            "read_only": not apply,
            "can_apply": False,
            "summary": {"candidates": 1},
            "application": {"ok": False},
        }

    monkeypatch.setattr(dream_runner, "execute_dream", failed)
    result = dream_runner.maybe_run(
        service=taxonomy_service, trigger="pytest", apply=True, force=True, max_attempts=1,
    )
    assert result["ok"] is False
    assert result["runs"][-1]["status"] == "dead_letter"
    assert result["runs"][-1]["error"] == "taxonomy_dream_application_failed"
    assert dream_runner._read_baseline("mp", "apply") == before


def test_invalid_review_and_corrupt_artifact_fail_closed(taxonomy_service, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(dream_runner, "_source_provenance", lambda: {})
    monkeypatch.setattr(dream_runner, "execute_dream", lambda *args, **kwargs: {
        "read_only": False, "can_apply": True, "summary": {"candidates": 0},
    })
    result = dream_runner.maybe_run(service=taxonomy_service, trigger="pytest", force=True, max_attempts=1)
    assert result["runs"][0]["error"] == "taxonomy_dream_review_invalid"
    run_id = result["runs"][0]["dream_run_id"]
    with session_scope() as session:
        record = session.get(TaxonomyDreamArtifactRecord, (run_id, "analysis"))
        assert record is not None
        record.content = "not-base64"
    with pytest.raises(RuntimeError, match="taxonomy_dream_artifact_corrupted"):
        get_dream_artifact(run_id, "analysis")


def test_interrupted_run_recovers_and_stale_finish_is_rejected(taxonomy_service):
    run_id = uuid4().hex
    with session_scope() as session:
        run = dream_runs.create_run(
            session, run_id, task_key="lease", trigger="pytest", mode="review", registry_mode="mp",
            base_release=0, normalization_release=1, options={}, manifest={}, trace_path="unused",
        )
        owner = run["lease_owner"]
        record = session.get(TaxonomyDreamRunRecord, run_id)
        assert record is not None
        record.lease_expires_at = utc_datetime() - timedelta(seconds=1)
        with pytest.raises(ValueError, match="taxonomy_dream_application_failed"):
            dream_runs.finish_run(
                session, run_id, owner, status="unknown", report={}, manifest={}, metrics={}, error=None, options={},
            )
    recovered = dream_runner.recover_interrupted_runs()
    assert run_id in recovered["interrupted"]
    stored = get_dream_run(run_id)
    assert stored["status"] == "interrupted"
    assert stored["error"] == "taxonomy_dream_lease_expired"
    with session_scope() as session:
        assert dream_runs.finish_run(
            session, run_id, owner, status="succeeded", report={}, manifest={}, metrics={}, error=None, options={},
        ) is None


def test_factory_empty_review_and_noop_apply_have_no_synthetic_release(normalization_service):
    service = RuntimeNativeTaxonomy(normalization_service)
    review = review_registry(service)
    assert review["release"] == 0
    assert review["registry_mode"] == "factory"
    assert review["read_only"] is True and review["can_apply"] is False
    applied = execute_dream(service, apply=True)
    assert applied["application"] == {"ok": True, "status": "unchanged", "version": 0, "refreshed_parsers": []}
    assert service.load_active() is None
