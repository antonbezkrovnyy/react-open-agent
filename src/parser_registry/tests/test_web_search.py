import parser_registry.services.websearch as registry_web


class FakeResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {"results": [{
            "title": "Junos RT_FLOW_SESSION_DENY",
            "url": "https://www.juniper.net/documentation/example",
            "content": "Session denied format",
            "engine": "example",
            "score": 1.5,
        }, {
            "title": "Malformed redirect",
            "url": "http:///go/v1/invalid",
            "content": "Must be excluded",
        }]}


def test_search_returns_compact_results(monkeypatch):
    captured = {}

    def fake_get(url, **kwargs):
        captured["url"] = url
        captured.update(kwargs)
        return FakeResponse()

    monkeypatch.setattr(registry_web.httpx, "get", fake_get)
    monkeypatch.setattr(registry_web, "config_value", lambda name: "http://127.0.0.1:58080" if name == "SEARXNG_BASE_URL" else None)
    result = registry_web.searxng_search("Juniper Junos RT_FLOW_SESSION_DENY")
    assert result["ok"] is True
    assert result["count"] == 1
    assert result["results"][0]["url"].startswith("https://www.juniper.net/")
    assert captured["url"] == "http://127.0.0.1:58080/search"
    assert captured["params"]["format"] == "json"
    assert captured["params"]["q"] == "Juniper Junos RT_FLOW_SESSION_DENY"


def test_search_rejects_raw_and_observed_ip():
    assert registry_web.searxng_search("<14>Feb 1 host RT_FLOW\nsession denied")["error"] == "unsafe_query"
    assert registry_web.searxng_search("Junos denied 192.0.2.1/4851")["error"] == "unsafe_query"
    assert registry_web.searxng_search("")["error"] == "empty_query"
    assert registry_web.searxng_search("Junos", limit=11)["error"] == "invalid_limit"


def test_search_network_failure_is_explicit(monkeypatch):
    monkeypatch.setattr(registry_web, "config_value", lambda name: None)
    monkeypatch.setattr(registry_web.httpx, "get", lambda *args, **kwargs: (_ for _ in ()).throw(TimeoutError()))
    result = registry_web.searxng_search("Juniper Junos")
    assert result == {"ok": False, "error": "searxng_unavailable", "message": "TimeoutError"}
