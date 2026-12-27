from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from parser_agent.agent.checkpoint import checkpoint_for_messages


def tool_message(index: int):
    return AIMessage(content="", tool_calls=[{
        "name": "execute_component",
        "args": {"pattern": f"pattern-{index}", "input": "alpha"},
        "id": f"call-{index}",
        "type": "tool_call",
    }])


def test_checkpoint_builds_tool_continuation_prompt_once_per_ten_tool_calls():
    messages = []
    for index in range(10):
        messages.append(tool_message(index))
        messages.append(ToolMessage(content='{"ok": false}', name="execute_component", tool_call_id=f"call-{index}"))

    checkpoint = checkpoint_for_messages(messages)

    assert checkpoint["tool_calls"] == 10
    assert checkpoint["marker"] == "TRAJECTORY_CHECKPOINT:10"
    assert "MEMORY" not in checkpoint["prompt"]
    assert "продолжай работу через tools" in checkpoint["prompt"]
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


def test_checkpoint_adds_deterministic_case_workspace():
    messages = [HumanMessage(content="case_id=case-workspace")]
    for index in range(10):
        messages.append(tool_message(index))
        messages.append(ToolMessage(content='{"ok": true}', name="execute_component", tool_call_id=f"call-{index}"))

    def status(case_id):
        assert case_id == "case-workspace"
        return {
            "ok": True,
            "status": "open",
            "verdict_preview": {"decision": "new_branch", "parser_id": "test.branch", "dispatch_status": "covered"},
            "filled": {"log_description": False, "reason": False, "report": False, "draft": True},
            "outstanding": ["log_description"],
            "next_action": "set_case(case_id='case-workspace', log_description=...)",
            "workspace": {
                "base_release": 0,
                "working_draft": {"draft_id": "draft-current", "status": "draft"},
                "published_draft_id": None,
                "published_release": None,
                "research_id": None,
            },
        }

    checkpoint = checkpoint_for_messages(messages, status_provider=status)
    assert checkpoint["workspace"]["working_draft"]["draft_id"] == "draft-current"
    assert checkpoint["workspace"]["next_action"].startswith("set_case")
    assert "plan/preview" in checkpoint["prompt"]
    assert "execute active" in checkpoint["prompt"]
    assert "set_case" in checkpoint["prompt"]
    assert "Следующим tool call выполни указанное next_action" in checkpoint["prompt"]
    assert "детерминированный workspace" in checkpoint["prompt"].lower()


def test_checkpoint_forces_submit_when_case_is_ready():
    messages = [HumanMessage(content="case_id=case-workspace"), *[tool_message(index) for index in range(20)]]

    def ready_status(case_id):
        return {
            "ok": True,
            "status": "open",
            "verdict_preview": {"decision": "extend", "parser_id": "test.branch", "dispatch_status": "covered"},
            "filled": {"log_description": True, "reason": True, "report": True, "draft": True},
            "outstanding": [],
            "next_action": "submit(case_id='case-workspace')",
            "workspace": {
                "base_release": 1,
                "working_draft": {"draft_id": "draft-published", "status": "published"},
                "published_draft_id": "draft-published",
                "published_release": 2,
                "research_id": None,
            },
        }

    checkpoint = checkpoint_for_messages(messages, status_provider=ready_status)
    assert "Следующим tool call вызови submit" in checkpoint["prompt"]
    assert "не редактируй published draft" in checkpoint["prompt"]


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
