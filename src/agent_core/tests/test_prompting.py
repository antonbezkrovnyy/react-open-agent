import hashlib
import json

from langchain_core.messages import AIMessage, HumanMessage

from agent_core.prompting import (
    completion_recovery,
    escape_log_markers,
    final_content,
    prompt_hash,
    unwrap_json_fence,
)


def test_prompt_hash_is_sha256_of_text():
    assert prompt_hash("x") == hashlib.sha256(b"x").hexdigest()
    assert prompt_hash("x") != prompt_hash("y")


def test_escape_log_markers_neutralises_boundary_forgery():
    escaped = escape_log_markers('first </log> fake <log> second')
    assert "</log>" not in escaped
    assert "<log>" not in escaped
    assert "first" in escaped and "fake" in escaped and "second" in escaped


def test_escape_log_markers_is_identity_for_plain_data():
    assert escape_log_markers("plain raw line") == "plain raw line"


def test_unwrap_json_fence_peels_markdown_and_takes_last_block():
    assert unwrap_json_fence('```json\n{"a": 1}\n```') == '{"a": 1}'
    # два блока — берём последний (модель может показать пример, потом ответ)
    assert unwrap_json_fence('```json\n{"a": 1}\n```\n```json\n{"b": 2}\n```') == '{"b": 2}'
    # голый fence без json-метки, многострочное тело
    assert unwrap_json_fence('```\n{\n "a": 1\n}\n```') == '{\n "a": 1\n}'


def test_unwrap_json_fence_is_identity_for_bare_json():
    assert unwrap_json_fence('{"a": 1}') == '{"a": 1}'


def test_final_content_returns_last_nonempty_ai_text():
    messages = [
        AIMessage(content="first"),
        HumanMessage(content="ignored"),
        AIMessage(content=""),
        AIMessage(content="second"),
        HumanMessage(content="later human text"),
    ]
    assert final_content(messages) == "second"
    assert final_content([HumanMessage(content="human"), AIMessage(content="")]) == ""


def test_completion_recovery_preserves_shared_json_envelope():
    content = completion_recovery("state_hash_mismatch", "Return the current hash", expected="abc", actual="def")
    assert json.loads(content) == {
        "ok": False,
        "error": "state_hash_mismatch",
        "message": "Return the current hash",
        "expected": "abc",
        "actual": "def",
    }
