import pytest

from normalization_agent.agent import batch as normalization_batch
from normalization_agent.agent.batch import BATCH_NORMALIZATION_TASK, run_normalization_batch
from normalization_agent.services.batch import normalization_queue
from normalization_agent.domain.models.registry import NormalizationSnapshot
from tests.test_normalization import RAW, runtime_snapshot


def test_queue_contains_missing_and_stale_parsers_with_family_scope():
    parser_snapshot, existing = runtime_snapshot()
    empty = NormalizationSnapshot()
    queue = normalization_queue(parser_snapshot, empty)
    assert [(item["parser_id"], item["reason"]) for item in queue] == [("test.auth", "missing")]
    stale = normalization_queue(parser_snapshot.model_copy(update={"version": 1}), existing)
    assert stale[0]["reason"] == "stale"
    assert normalization_queue(parser_snapshot, empty, family="other.family") == []
    assert normalization_queue(parser_snapshot, existing) == []


def test_batch_guard_error_emitters():
    parser_snapshot, _ = runtime_snapshot()
    with pytest.raises(ValueError) as invalid_limit:
        run_normalization_batch(parser_snapshot, NormalizationSnapshot(), limit=0)
    assert str(invalid_limit.value) == "batch limit must be positive"

    parser = parser_snapshot.parsers[0].model_copy(update={"evidence": []})
    missing = run_normalization_batch(
        parser_snapshot.model_copy(update={"parsers": [parser]}),
        NormalizationSnapshot(),
        limit=1,
    )
    assert missing["ok"] is False
    assert missing["results"][0]["error"] == "ValueError: missing_parser_evidence"
    assert missing["results"][0]["error"].removeprefix("ValueError: ") == "missing_parser_evidence"


def test_batch_uses_fixed_generic_task_and_aggregates_metrics(monkeypatch, postgres_registry):
    parser_snapshot, normalization_snapshot = runtime_snapshot()
    normalization_snapshot = NormalizationSnapshot()
    captured = {}

    def fake_suggest(message, raw, parser_id, work, parser_snapshot, normalization_snapshot):
        captured.update({"message": message, "raw": raw, "parser_id": parser_id})
        return {
            "ok": False,
            "error": "stop_for_test",
            "model_metrics": {"model_calls": 2, "input_tokens": 20, "output_tokens": 10, "total_tokens": 30},
        }

    monkeypatch.setattr(normalization_batch.normalization_agent, "suggest", fake_suggest)
    result = run_normalization_batch(parser_snapshot, normalization_snapshot, family="test")
    assert result["ok"] is False
    assert result["queued"] == 1
    assert result["failed"] == 1
    assert result["model_calls"] == 2
    assert result["total_tokens"] == 30
    assert result["draft"] is None
    assert captured == {
        "message": BATCH_NORMALIZATION_TASK,
        "raw": RAW,
        "parser_id": "test.auth",
    }


def test_batch_merges_scoped_work_without_dropping_previous_profiles(monkeypatch, postgres_registry):
    from normalization_agent.services.workbench import normalization_work
    from parser_agent.domain.models.contracts import parser_output_contract

    parser_snapshot, source_snapshot = runtime_snapshot()
    second = parser_snapshot.parsers[0].model_copy(update={"parser_id": "test.other"})
    parser_snapshot = parser_snapshot.model_copy(update={"parsers": [parser_snapshot.parsers[0], second]})
    empty = NormalizationSnapshot()
    source_profile = source_snapshot.normalization_profiles[0]

    def fake_suggest(message, raw, parser_id, work, parser_snapshot, normalization_snapshot):
        profile = source_profile.model_copy(update={
            "parser_id": parser_id,
            "parser_release": parser_snapshot.version,
            "parser_schema_version": parser_output_contract(
                next(item for item in parser_snapshot.parsers if item.parser_id == parser_id),
                parser_snapshot.version,
            ).schema_version,
        })
        work = normalization_work(normalization_snapshot, parser_id)
        work["normalization_profiles"] = [profile.model_dump(mode="json")]
        return {"ok": True, "work": work, "model_metrics": {"model_calls": 1, "input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}

    monkeypatch.setattr(normalization_batch.normalization_agent, "suggest", fake_suggest)
    result = run_normalization_batch(parser_snapshot, empty, family="test")
    assert result["succeeded"] == 2
    assert result["model_calls"] == 2
    assert {profile["parser_id"] for profile in result["work"]["normalization_profiles"]} == {"test.auth", "test.other"}


def test_batch_can_emit_run_specific_trace_context(monkeypatch, postgres_registry, tmp_path):
    parser_snapshot, _ = runtime_snapshot()
    captured = {}

    def fake_suggest(message, raw, parser_id, work, parser_snapshot, normalization_snapshot, **kwargs):
        captured.update(kwargs)
        return {"ok": False, "error": "stop_for_test", "model_metrics": {}}

    monkeypatch.setattr(normalization_batch.normalization_agent, "suggest", fake_suggest)
    result = run_normalization_batch(
        parser_snapshot,
        NormalizationSnapshot(),
        trajectory_dir=tmp_path,
        checkpoint_interval=3,
    )
    trace = tmp_path / "test.auth.trace.jsonl"
    assert captured["trajectory_path"] == trace
    assert captured["checkpoint_interval"] == 3
    assert captured["trace_context"]["batch"] is True
    assert captured["trace_context"]["research_id"] == result["results"][0]["research_id"]
    assert captured["trace_context"]["evidence_id"] == result["results"][0]["evidence_id"]
    assert captured["trace_context"]["parser_release"] == parser_snapshot.version
    assert result["results"][0]["trace"] == str(trace)
