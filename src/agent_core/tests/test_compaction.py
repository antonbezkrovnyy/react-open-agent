from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
import pytest

from agent_core.compaction import (
    COMPACTED_PREFIX,
    compaction_middleware,
    fold_tool_call_arguments,
    fold_tool_messages,
)


def ai_round(tool_id: str, name: str) -> list:
    return [
        AIMessage(content="", tool_calls=[{"name": name, "args": {}, "id": tool_id, "type": "tool_call"}]),
        ToolMessage(content="x" * 1000, tool_call_id=tool_id, name=name),
    ]


def messages_with_rounds(rounds: int) -> list:
    messages = [HumanMessage(content="start")]
    for index in range(rounds):
        messages.extend(ai_round(f"call-{index}", f"tool_{index}"))
    return messages


def test_old_rounds_folded_recent_untouched():
    messages = messages_with_rounds(5)
    folded, folds = fold_tool_messages(messages, keep_rounds=2)
    assert folds == 3
    tool_messages = [m for m in folded if isinstance(m, ToolMessage)]
    assert all(str(m.content).startswith(COMPACTED_PREFIX) for m in tool_messages[:3])
    assert all(not str(m.content).startswith(COMPACTED_PREFIX) for m in tool_messages[3:])
    # pairing цел: tool_call_id и status сохранены, порядок тот же
    assert [m.tool_call_id for m in folded if isinstance(m, ToolMessage)] == [f"call-{i}" for i in range(5)]


def test_folding_is_idempotent_and_keeps_short_history():
    messages = messages_with_rounds(4)
    once, folds_once = fold_tool_messages(messages, keep_rounds=1)
    twice, folds_twice = fold_tool_messages(once, keep_rounds=1)
    assert folds_once == 3
    assert folds_twice == 0
    assert twice is once or [str(m.content) for m in twice] == [str(m.content) for m in once]

    untouched, folds = fold_tool_messages(messages_with_rounds(2), keep_rounds=2)
    assert folds == 0 and len(untouched) == 5


def test_digest_carries_name_status_and_size():
    messages = messages_with_rounds(3)
    folded, _ = fold_tool_messages(messages, keep_rounds=0, preview=10)
    digest = str(next(m for m in folded if isinstance(m, ToolMessage)).content)
    assert "tool_0" in digest and "status=success" in digest and "bytes=1000" in digest


def test_middleware_folds_request_without_touching_history():
    captured: dict = {}
    seen: list[int] = []

    def handler(request):
        captured["request"] = request
        return "response"

    middleware = compaction_middleware(keep_rounds=1, on_fold=seen.append)
    messages = messages_with_rounds(3)

    class FakeRequest:
        def __init__(self, messages):
            self.messages = messages

        def override(self, **overrides):
            return FakeRequest(overrides["messages"])

    result = middleware.wrap_model_call(FakeRequest(messages), handler)
    assert result == "response"
    assert seen == [2]
    assert captured["request"] is not None
    # история не мутирована: оригинальные ToolMessage дословны
    assert all(len(str(m.content)) == 1000 for m in messages if isinstance(m, ToolMessage))


def test_old_ai_tool_arguments_fold_without_breaking_call_pairing():
    messages = messages_with_rounds(3)
    large = AIMessage(content="", tool_calls=[{
        "name": "save_draft",
        "args": {"draft_id": "d1", "composites": [{"pattern": "x" * 1000}]},
        "id": "large-call",
        "type": "tool_call",
    }])
    messages[1] = large
    folded, folds = fold_tool_call_arguments(messages, keep_rounds=1, preview=40)

    assert folds == 1
    changed = next(m for m in folded if isinstance(m, AIMessage) and any(c["id"] == "large-call" for c in m.tool_calls))
    args = changed.tool_calls[0]["args"]
    assert args["_compacted"] is True and args["argument_bytes"] > 1000
    assert changed.tool_calls[0]["id"] == "large-call"
    assert large.tool_calls[0]["args"]["composites"][0]["pattern"] == "x" * 1000
    recent = next(m for m in folded if isinstance(m, AIMessage) and any(c["id"] == "call-2" for c in m.tool_calls))
    assert recent.tool_calls[0]["args"] == {}


def test_middleware_option_counts_folded_results_and_arguments():
    seen: list[int] = []
    middleware = compaction_middleware(keep_rounds=1, preview=10, on_fold=seen.append, fold_calls=True)
    messages = messages_with_rounds(2)
    messages[1].tool_calls[0]["args"] = {"large": "x" * 100}

    class FakeRequest:
        def __init__(self, messages):
            self.messages = messages

        def override(self, **overrides):
            return FakeRequest(overrides["messages"])

    middleware.wrap_model_call(FakeRequest(messages), lambda request: "ok")
    assert seen == [2]


def test_negative_keep_rounds_is_rejected():
    with pytest.raises(ValueError, match="keep_rounds must be >= 0"):
        fold_tool_messages([], keep_rounds=-1)
