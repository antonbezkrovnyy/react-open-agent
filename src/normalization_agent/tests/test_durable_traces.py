"""Incremental database persistence for Normalization trajectories."""

from normalization_agent.services import traces as trace_service


def test_durable_trajectory_is_queryable_before_final_status(tmp_path, monkeypatch):
    monkeypatch.setenv("NORMALIZATION_DATABASE_URL", f"sqlite:///{tmp_path / 'traces.db'}")
    path = tmp_path / "trace.jsonl"
    recorder = trace_service.durable_trajectory(path, {"parser_id": "custom.event"}, {
        "runtime_run_id": "f" * 32,
        "case_id": "case-1",
        "research_id": "1",
        "parser_id": "custom.event",
        "parser_release": 1,
        "normalization_release": 2,
    })

    recorder.record("custom_checkpoint", value=42)
    during = trace_service.get(recorder.trace_id)
    assert during is not None
    assert during["status"] == "running"
    assert "custom_checkpoint" in during["content"]
    assert during["case_id"] == "case-1"
    recorder.close()

    finalized = trace_service.save_from_file(
        trace_id=recorder.trace_id,
        path=path,
        runtime_run_id="f" * 32,
        case_id="case-1",
        research_id="1",
        parser_id="custom.event",
        status="failed",
        parser_release=1,
        normalization_release=2,
        retention=5,
    )
    assert finalized["trace_id"] == recorder.trace_id
    assert trace_service.get(recorder.trace_id)["status"] == "failed"
