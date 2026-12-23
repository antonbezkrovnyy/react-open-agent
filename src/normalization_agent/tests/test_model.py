from normalization_agent.agent import model as model_module


def test_model_uses_shared_qwen_defaults_and_all_runtime_controls(monkeypatch, tmp_path):
    empty_env = tmp_path / "empty.env"
    empty_env.write_text("", encoding="utf-8")
    monkeypatch.setenv("PARSER_ENV_FILE", str(empty_env))
    monkeypatch.delenv("PARSER_AI_MODEL", raising=False)
    monkeypatch.delenv("PARSER_AI_BASE_URL", raising=False)
    monkeypatch.setenv("PARSER_AI_API_KEY", "test-key")
    monkeypatch.setenv("PARSER_AI_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("PARSER_AI_TEMPERATURE", "0.25")
    monkeypatch.setenv("PARSER_AI_MAX_RETRIES", "2")
    monkeypatch.setenv("PARSER_AI_STREAMING", "false")
    captured = {}

    def fake_model(**kwargs):
        captured.update(kwargs)
        return kwargs

    monkeypatch.setattr(model_module, "make_chat_model", fake_model)
    result = model_module.make_model()

    assert result["model"] == "qwen4-unlim-xl"
    assert result["base_url"] == "https://api.neuraldeep.ru/v1"
    assert result["api_key"] == "test-key"
    assert result["timeout_seconds"] == 12.5
    assert result["temperature"] == 0.25
    assert result["max_retries"] == 2
    assert result["streaming"] is False
