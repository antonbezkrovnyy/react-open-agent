import hashlib

from agent_core.prompting import escape_log_markers, prompt_hash, unwrap_json_fence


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
