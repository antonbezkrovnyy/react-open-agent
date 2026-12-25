import json

from agent_core.trajectory import TrajectoryRecorder, select_trace_bytes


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


def test_trajectory_on_write_publishes_each_event_immediately(tmp_path):
    writes = []
    recorder = TrajectoryRecorder(
        tmp_path / "trace.jsonl",
        {"test": True},
        on_write=lambda trace_id, raw: writes.append((trace_id, raw)),
    )

    recorder.record("first_event", value=1)
    assert len(writes) == 2
    recorder.record("second_event", value=2)
    assert len(writes) == 3
    trace_id = recorder.trace_id
    assert all(item[0] == trace_id for item in writes)
    assert b"trace_start" in writes[0][1]
    assert b"first_event" in writes[1][1]
    assert b"second_event" in writes[2][1]
    recorder.close()
    assert b"second_event" in writes[-1][1]


def test_select_trace_bytes_preserves_exact_owned_lines():
    first = b'{"trace_id":"first","event":"one"}\n'
    second = b'{"trace_id":"second","event":"two"}\n'
    third = b'{"trace_id":"first","event":"three"}\n'

    selected = select_trace_bytes(first + second + third, "first")

    assert selected == first + third
