"""Durable taxonomy trace catalog and corruption rejection."""

import json

import pytest

from taxonomy_agent.services import traces as trace_service


def test_trace_roundtrip_has_all_release_scopes_and_no_host_path(monkeypatch, tmp_path):
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", f"sqlite:///{(tmp_path / 'catalog.db').as_posix()}")
    trace_id = "a" * 32
    runtime_run_id = "b" * 32
    path = tmp_path / "trace.jsonl"
    path.write_text(
        json.dumps({"trace_id": trace_id, "event": "trace_start", "runtime_run_id": runtime_run_id}) + "\n"
        + json.dumps({"trace_id": trace_id, "event": "trace_summary"}) + "\n",
        encoding="utf-8",
    )
    saved = trace_service.save_from_file(
        trace_id=trace_id,
        path=path,
        runtime_run_id=runtime_run_id,
        case_id="case-1",
        research_id="11",
        parser_id="custom.event",
        status="succeeded",
        parser_release=2,
        normalization_release=3,
        taxonomy_release=4,
        retention=5,
    )
    assert saved["trace_id"] == trace_id
    stored = trace_service.get(trace_id)
    assert stored["runtime_run_id"] == runtime_run_id
    assert stored["parser_release"] == 2
    assert stored["normalization_release"] == 3
    assert stored["taxonomy_release"] == 4
    assert "path" not in stored
    assert '"event": "trace_start"' in stored["content"]
    assert trace_service.list_traces(runtime_run_id=runtime_run_id)[0]["trace_id"] == trace_id
    assert trace_service.list_traces(runtime_run_id="0" * 32) == []


def test_retention_preserves_running_traces(monkeypatch, tmp_path):
    # D7: retention prunes only completed work; active running traces are never deleted.
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", f"sqlite:///{(tmp_path / 'catalog.db').as_posix()}")

    def save(trace_id: str, status: str) -> None:
        path = tmp_path / f"{trace_id}.jsonl"
        path.write_text(json.dumps({"trace_id": trace_id, "event": "trace_start"}) + "\n", encoding="utf-8")
        trace_service.save_from_file(
            trace_id=trace_id,
            path=path,
            runtime_run_id=None,
            case_id=None,
            research_id=None,
            parser_id="custom.event",
            status=status,
            parser_release=0,
            normalization_release=0,
            taxonomy_release=0,
            retention=5,
        )

    for index in range(6):
        save(f"success-{index}", "succeeded")
        save(f"failure-{index}", "failed")
    save("active-running", "running")

    assert trace_service.get("active-running")["status"] == "running"
    succeeded_ids = {item["trace_id"] for item in trace_service.list_traces(status="succeeded")}
    failed_ids = {item["trace_id"] for item in trace_service.list_traces(status="failed")}
    assert "success-0" not in succeeded_ids
    assert "failure-0" not in failed_ids
    assert "success-5" in succeeded_ids
    assert "failure-5" in failed_ids


def test_invalid_or_missing_trace_is_rejected(monkeypatch, tmp_path):
    monkeypatch.setenv("TAXONOMY_DATABASE_URL", f"sqlite:///{(tmp_path / 'invalid.db').as_posix()}")
    invalid = tmp_path / "invalid.jsonl"
    invalid.write_text("not-json\n", encoding="utf-8")
    with pytest.raises(ValueError, match="taxonomy_trace_invalid"):
        trace_service.save_from_file(
            trace_id="a" * 32,
            path=invalid,
            runtime_run_id=None,
            case_id=None,
            research_id=None,
            parser_id="custom.event",
            status="failed",
            parser_release=0,
            normalization_release=0,
            taxonomy_release=0,
            retention=5,
        )

    missing = tmp_path / "missing.jsonl"
    missing.write_text(json.dumps({"trace_id": "other", "event": "trace_start"}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="taxonomy_trace_missing"):
        trace_service.save_from_file(
            trace_id="a" * 32,
            path=missing,
            runtime_run_id=None,
            case_id=None,
            research_id=None,
            parser_id="custom.event",
            status="failed",
            parser_release=0,
            normalization_release=0,
            taxonomy_release=0,
            retention=5,
        )
