import json

from agent_core.trajectory import TrajectoryRecorder


def test_trajectory_buffered_writes_are_flushed_on_close(tmp_path):
    path = tmp_path / "trace.jsonl"
    recorder = TrajectoryRecorder(path, {"test": True})
    for index in range(18):
        recorder.record("event", index=index)
    recorder.close()

    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 19
    assert rows[0]["event"] == "trace_start"
    assert rows[-1]["index"] == 17
    assert recorder.summary()["events"] == 19


def test_trajectory_flags_duplicate_tool_calls(tmp_path):
    recorder = TrajectoryRecorder(tmp_path / "trace.jsonl")
    call = {"name": "search", "args": {"q": "b"}, "id": "1"}
    recorder.record_tool_call(call)
    recorder.record_tool_call({"name": "search", "args": {"q": "b"}, "id": "2"})
    recorder.record_tool_call({"name": "search", "args": {"q": "c"}, "id": "3"})
    summary = recorder.summary()
    recorder.close()

    # дубликат — по fingerprint(name+args), не по id вызова
    assert summary["duplicate_tool_calls"] == 1
    assert summary["tools"]["search"]["calls"] == 3
