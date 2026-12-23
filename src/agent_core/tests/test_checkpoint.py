from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agent_core.checkpoint import CheckpointStore, bounded


def test_checkpoint_state_is_incremental_and_bounded():
    messages = [HumanMessage(content="case_id=case-1")]
    store = CheckpointStore(clip_chars=5)
    first = store.state_for(messages)
    messages.append(AIMessage(content="TRAJECTORY_CHECKPOINT:1", tool_calls=[{
        "id": "call-1",
        "name": "inspect",
        "args": {"long": "abcdefgh"},
    }]))
    second = store.state_for(messages)
    assert second is first
    assert second.tool_calls == 1
    assert second.attempts[0]["arguments"] == '{"lon…'
    messages.append(ToolMessage(content="123456789", tool_call_id="call-1", name="inspect"))
    store.state_for(messages)
    assert first.attempts[0]["result"] == "12345…"


def test_checkpoint_state_resets_when_message_history_is_replaced_by_shorter_list():
    messages = [AIMessage(content="", tool_calls=[{"id": "1", "name": "save", "args": {}}])]
    store = CheckpointStore()
    state = store.state_for(messages)
    assert state.tool_calls == 1
    messages.clear()
    assert store.state_for(messages) is state
    assert state.tool_calls == 0
    assert state.attempts == []


def test_checkpoint_store_evicts_oldest_identity_without_reusing_live_state():
    store = CheckpointStore(max_states=2)
    first = [HumanMessage(content="first")]
    second = [HumanMessage(content="second")]
    third = [HumanMessage(content="third")]
    store.state_for(first)
    store.state_for(second)
    store.state_for(third)
    recreated = store.state_for(first)
    assert recreated.messages is first
    assert recreated.tool_calls == 0


def test_bounded_keeps_strings_and_uses_visible_ellipsis():
    assert bounded("abc", 3) == "abc"
    assert bounded("abcd", 3) == "abc…"
    assert bounded({"x": 1}, 100) == '{"x": 1}'
