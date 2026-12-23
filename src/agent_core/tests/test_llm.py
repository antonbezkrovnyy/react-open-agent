import pytest

import agent_core.llm as llm


class FakeChatDeepSeek:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


def test_make_chat_model_builds_deterministic_agent_model(monkeypatch):
    monkeypatch.setattr(llm, "ChatDeepSeek", FakeChatDeepSeek)
    model = llm.make_chat_model(model="m", base_url="http://x/v1", api_key="k", timeout_seconds=12.5)
    assert model.kwargs["model"] == "m"
    assert model.kwargs["base_url"] == "http://x/v1"
    assert str(model.kwargs["api_key"]) != "k"  # SecretStr, а не открытый ключ
    assert model.kwargs["temperature"] == 0
    assert model.kwargs["max_retries"] == 5
    assert model.kwargs["streaming"] is True
    assert model.kwargs["max_tokens"] == llm.DEFAULT_MAX_OUTPUT_TOKENS
    assert model.kwargs["timeout"] is not None


def test_make_chat_model_accepts_explicit_runtime_controls(monkeypatch):
    monkeypatch.setattr(llm, "ChatDeepSeek", FakeChatDeepSeek)
    model = llm.make_chat_model(
        model="m",
        base_url="http://x/v1",
        api_key="k",
        timeout_seconds=12.5,
        temperature=0.2,
        max_retries=1,
        streaming=False,
        max_tokens=4096,
    )
    assert model.kwargs["temperature"] == 0.2
    assert model.kwargs["max_retries"] == 1
    assert model.kwargs["streaming"] is False
    assert model.kwargs["max_tokens"] == 4096


def test_make_chat_model_without_key_passes_none(monkeypatch):
    monkeypatch.setattr(llm, "ChatDeepSeek", FakeChatDeepSeek)
    model = llm.make_chat_model(model="m", base_url="http://x/v1", api_key=None, timeout_seconds=1)
    assert model.kwargs["api_key"] is None


def test_make_chat_model_rejects_non_positive_timeout():
    with pytest.raises(ValueError, match="timeout_seconds must be positive"):
        llm.make_chat_model(model="m", base_url="http://x/v1", api_key="k", timeout_seconds=0)


def test_make_chat_model_enforces_qwen_output_budget():
    with pytest.raises(ValueError, match="max_tokens must be positive"):
        llm.make_chat_model(model="m", base_url="http://x/v1", api_key="k", timeout_seconds=1, max_tokens=0)
    with pytest.raises(ValueError, match="max_tokens exceeds model context"):
        llm.make_chat_model(
            model="m",
            base_url="http://x/v1",
            api_key="k",
            timeout_seconds=1,
            max_tokens=llm.MODEL_CONTEXT_TOKENS + 1,
        )
