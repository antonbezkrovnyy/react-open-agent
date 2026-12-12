import hashlib

from agent_core.prompting import escape_log_markers, prompt_hash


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
