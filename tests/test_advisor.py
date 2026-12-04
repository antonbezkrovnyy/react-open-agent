from langchain_core.messages import AIMessage

from webui.server import advisor


def test_advisor_uses_read_only_tools_and_returns_text(monkeypatch):
    captured = {}

    class FakeAgent:
        def invoke(self, payload):
            captured["payload"] = payload
            return {"messages": [AIMessage(content="Используйте существующий Atom IPV4.")]}

    def fake_create_agent(model, tools, system_prompt):
        captured["tools"] = [item.name for item in tools]
        captured["system_prompt"] = system_prompt
        return FakeAgent()

    monkeypatch.setattr(advisor, "make_model", lambda: object())
    monkeypatch.setattr(advisor, "create_agent", fake_create_agent)
    result = advisor.chat("Что переиспользовать?", "raw", {"parsers": [{"parser_id": "custom.event"}]})
    assert result == {"ok": True, "text": "Используйте существующий Atom IPV4."}
    assert captured["tools"] == ["inspect", "web_search", "execute", "preview_current"]
    assert "save_draft" not in captured["tools"]
    assert "publish_draft" not in captured["tools"]
    assert "custom.event" in captured["payload"]["messages"][0]["content"]
