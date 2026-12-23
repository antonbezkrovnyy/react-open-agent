from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from agent_core.loop import RunState, recover_partial_messages, scan_tool_messages


def ai_call(identifier="call-1", name="save", value=1):
    return AIMessage(content="", tool_calls=[{
        "id": identifier,
        "name": name,
        "args": {"value": value},
    }])


def failed_result(identifier="call-1", name="save"):
    return ToolMessage(content='{"ok": false, "error": "invalid"}', tool_call_id=identifier, name=name)


def correction(name):
    return f"Change the repeated {name} call"


def test_scan_tracks_parallel_calls_and_forwards_neutral_outcomes():
    state = RunState()
    seen = []
    calls = AIMessage(content="", tool_calls=[
        {"id": "a", "name": "save", "args": {"x": 1}},
        {"id": "b", "name": "inspect", "args": {"x": 2}},
    ])
    results = [
        ToolMessage(content='{"ok": true, "candidate_hash": "hash"}', tool_call_id="a", name="save"),
        ToolMessage(content="not-json", tool_call_id="b", name="inspect"),
    ]

    scan_tool_messages([calls, *results], state, {"save"}, correction, on_result=lambda _, out: seen.append(out))

    assert state.tool_calls == 2
    assert state.pending_tool_operations == {}
    assert [out.operation_name for out in seen] == ["save", "inspect"]
    assert seen[0].payload["candidate_hash"] == "hash"
    assert seen[0].failed is False
    assert seen[1].payload == {}
    assert state.mutation_generation == 1


def test_only_repeated_failed_mutation_reaches_kill_guard():
    state = RunState()
    scan_tool_messages([ai_call(), failed_result()], state, {"save"}, correction)
    assert state.pending_correction is None
    scan_tool_messages([ai_call(), failed_result()], state, {"save"}, correction)
    assert state.pending_correction == "Change the repeated save call"
    with pytest.raises(RuntimeError, match="repeated_failed_tool_operation"):
        scan_tool_messages([ai_call(), failed_result()], state, {"save"}, correction)


def test_read_only_failure_repeats_never_raise():
    state = RunState()
    for _ in range(3):
        scan_tool_messages([ai_call(name="inspect"), failed_result(name="inspect")], state, set(), correction)
    assert state.pending_correction == "Change the repeated inspect call"


def test_recover_partial_messages_uses_checkpointer_and_records_history():
    first = AIMessage(content="first")
    second = AIMessage(content="second")
    agent = SimpleNamespace(
        checkpointer=object(),
        get_state=lambda config: SimpleNamespace(values={"messages": [first, second]}),
    )
    events = []
    trajectory = SimpleNamespace(
        record_message=lambda source, item: events.append((source, item.content)),
        record=lambda kind, **payload: events.append((kind, payload)),
    )

    assert recover_partial_messages(agent, {}, trajectory) == 2
    assert events[0] == ("agent", "first")
    assert events[1] == ("agent", "second")
    assert events[2] == ("recursion_partial_recovered", {"messages": 2})
    assert recover_partial_messages(SimpleNamespace(), {}, trajectory) == 0
