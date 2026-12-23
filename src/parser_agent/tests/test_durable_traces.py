"""Incremental Parser trajectory persistence, including shared append-only JSONL."""

from contextlib import nullcontext

from parser_agent.services import observation_traces


def test_durable_trajectory_persists_running_segment_without_other_traces(tmp_path, monkeypatch):
    writes = []
    monkeypatch.setattr(observation_traces, "session_scope", lambda: nullcontext())
    monkeypatch.setattr(observation_traces.observation_traces, "put_trace", lambda session, **kwargs: writes.append(kwargs))
    path = tmp_path / "shared.jsonl"
    first = observation_traces.durable_trajectory(path, {"case_id": "case-1"}, {
        "case_id": "case-1",
        "runtime_run_id": "a" * 32,
    })
    first.record("first_only")

    second = observation_traces.durable_trajectory(path, {"case_id": "case-2"}, {
        "case_id": "case-2",
        "runtime_run_id": "b" * 32,
    })
    first.close()
    second.record("second_only")
    second.close()

    current = writes[-1]
    content = current["raw"].decode("utf-8")
    assert current["trace_id"] == second.trace_id
    assert current["status"] == "running"
    assert current["case_id"] == "case-2"
    assert current["runtime_run_id"] == "b" * 32
    assert "second_only" in content
    assert "first_only" not in content
