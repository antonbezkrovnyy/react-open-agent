from langchain_core.messages import AIMessage

from web.server import advisor


def test_advisor_has_no_save_or_publish_without_save_request(monkeypatch):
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
    assert captured["tools"] == ["inspect", "web_search", "execute", "preview_current", "upsert_current_component"]
    assert "save_current_work" not in captured["tools"]
    assert "publish_draft" not in captured["tools"]
    assert "custom.event" in captured["payload"]["messages"][0]["content"]


def test_advisor_creates_and_inserts_literal_without_saving(monkeypatch):
    class FakeAgent:
        def invoke(self, payload):
            upsert = next(item for item in captured["tools"] if item.name == "upsert_current_component")
            result = upsert.invoke({
                "kind": "literal",
                "component": {"name": "STATUS", "values": ["ok"], "negative_examples": ["fail"], "description": "Статус"},
                "insert": True,
            })
            assert result["ok"] is True
            return {"messages": [AIMessage(content="Literal добавлен в рабочую копию")]}

    captured = {}
    monkeypatch.setattr(advisor, "make_model", lambda: object())
    monkeypatch.setattr(advisor, "create_agent", lambda model, tools, system_prompt: captured.setdefault("tools", tools) and FakeAgent())
    result = advisor.chat("Добавь literal", "ok", {"parsers": [{"parser_id": "custom.event", "layers": []}]})
    assert result["text"] == "Literal добавлен в рабочую копию"
    assert result["work"]["literals"][0]["name"] == "STATUS"
    assert result["work"]["composites"][0]["pattern"] == "%{STATUS}"
    assert result["work"]["parsers"][0]["layers"][0]["composite"] == "CUSTOM_EVENT_ROOT"
    assert "draft" not in result


def test_advisor_saves_only_after_explicit_request_and_confirmation(monkeypatch):
    from parser_agent.agent import tools as registry_tools

    captured = {}

    class FakeAgent:
        def invoke(self, payload):
            save = next(item for item in captured["tools"] if item.name == "save_current_work")
            result = save.invoke({"confirm": True})
            assert result["ok"] is True
            return {"messages": [AIMessage(content="Draft сохранён")]}

    monkeypatch.setattr(advisor, "make_model", lambda: object())
    monkeypatch.setattr(advisor, "create_agent", lambda model, tools, system_prompt: captured.setdefault("tools", tools) and FakeAgent())
    from types import SimpleNamespace
    monkeypatch.setattr(registry_tools, "save_draft", SimpleNamespace(invoke=lambda payload: {"ok": True, "draft_id": "d1"}))
    result = advisor.chat("Сохрани текущую работу", "", {})
    assert result["draft"] == {"ok": True, "draft_id": "d1"}
    assert "publish_draft" not in [item.name for item in captured["tools"]]


def test_failed_upsert_rolls_back_only_current_change(monkeypatch):
    captured = {}

    class FakeAgent:
        def invoke(self, payload):
            upsert = next(item for item in captured["tools"] if item.name == "upsert_current_component")
            first = upsert.invoke({
                "kind": "literal",
                "component": {"name": "STATUS", "values": ["ok"], "negative_examples": ["fail"], "description": "Status"},
            })
            assert first["ok"] is True
            second = upsert.invoke({
                "kind": "literal",
                "component": {"name": "BROKEN", "values": [], "negative_examples": [], "description": "Broken"},
            })
            assert second["ok"] is False
            return {"messages": [AIMessage(content="Первое изменение сохранено в working copy")]}

    monkeypatch.setattr(advisor, "make_model", lambda: object())
    monkeypatch.setattr(advisor, "create_agent", lambda model, tools, system_prompt: captured.setdefault("tools", tools) and FakeAgent())
    result = advisor.chat("Проверь два изменения", "", {"parsers": []})

    assert result["work"]["literals"][0]["name"] == "STATUS"
    assert all(item["name"] != "BROKEN" for item in result["work"]["literals"])
    assert result["changes"] == [{"operation": "upsert", "kind": "literal", "name": "STATUS"}]


def test_save_request_recognizes_explicit_negation():
    assert advisor.save_requested("Сохрани текущую работу") is True
    assert advisor.save_requested("Проверь, но не сохраняй") is False
    assert advisor.save_requested("Do not save this work") is False
