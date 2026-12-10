from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from parser_registry.agent.checkpoint import checkpoint_for_messages


def tool_message(index: int):
    return AIMessage(content="", tool_calls=[{
        "name": "execute_component",
        "args": {"pattern": f"pattern-{index}", "input": "alpha"},
        "id": f"call-{index}",
        "type": "tool_call",
    }])


def test_checkpoint_builds_memory_prompt_once_per_ten_tool_calls():
    messages = []
    for index in range(10):
        messages.append(tool_message(index))
        messages.append(ToolMessage(content='{"ok": false}', name="execute_component", tool_call_id=f"call-{index}"))

    checkpoint = checkpoint_for_messages(messages)

    assert checkpoint["tool_calls"] == 10
    assert checkpoint["marker"] == "TRAJECTORY_CHECKPOINT:10"
    assert "MEMORY" in checkpoint["prompt"]
    assert "pattern-9" in checkpoint["prompt"]
    assert checkpoint["attempts"][-1]["result"] == '{"ok": false}'
    assert checkpoint_for_messages(messages[:2]) is None
    assert checkpoint_for_messages([*messages, HumanMessage(content=checkpoint["prompt"])]) is None


def test_checkpoint_uses_current_observation_attempt_count():
    messages = [tool_message(index) for index in range(20)]

    checkpoint = checkpoint_for_messages(messages)

    assert checkpoint["marker"] == "TRAJECTORY_CHECKPOINT:20"
    assert len(checkpoint["attempts"]) == 10
    assert checkpoint["attempts"][0]["arguments"].find("pattern-10") >= 0


def test_checkpoint_reuses_state_for_appended_messages():
    messages = []
    for index in range(10):
        messages.append(tool_message(index))
        messages.append(ToolMessage(content='{"ok": true}', name="execute_component", tool_call_id=f"call-{index}"))
    assert checkpoint_for_messages(messages)["tool_calls"] == 10

    for index in range(10, 20):
        messages.append(tool_message(index))
        messages.append(ToolMessage(content='{"ok": true}', name="execute_component", tool_call_id=f"call-{index}"))
    checkpoint = checkpoint_for_messages(messages)
    assert checkpoint["tool_calls"] == 20
    assert len(checkpoint["attempts"]) == 10
    assert "pattern-19" in checkpoint["attempts"][-1]["arguments"]
