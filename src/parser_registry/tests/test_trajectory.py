import json

from parser_registry.agent.trajectory import TrajectoryRecorder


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
