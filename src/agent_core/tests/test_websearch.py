"""Гарды обезличивания — контракт ядра: ни один запрет не уходит в сеть."""
from agent_core.websearch import searxng_search


def read_config(**values):
    return lambda name: values.get(name)


class FakeHttp:
    def __init__(self, payload=None, error=None):
        self.payload = payload or {"results": []}
        self.error = error
        self.calls = []

    class _Response:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error is not None:
            raise self.error
        return FakeHttp._Response(self.payload)


def test_guards_reject_before_any_network():
    http = FakeHttp()
    config = read_config(SEARXNG_BASE_URL="http://s.x")
    assert searxng_search("", config_value=config, http=http)["error"] == "empty_query"
    assert searxng_search("Junos denied\n<134>Oct 21 host", config_value=config, http=http)["error"] == "unsafe_query"
    assert searxng_search("Junos denied 192.0.2.1/4851", config_value=config, http=http)["error"] == "unsafe_query"
    assert searxng_search("src=2001:db8::1 eventTime=now", config_value=config, http=http)["error"] == "unsafe_query"
    assert searxng_search(
        "Accepted password for alice from host.example.com",
        config_value=config,
        http=http,
    )["error"] == "unsafe_query"
    assert searxng_search("Junos", 11, config_value=config, http=http)["error"] == "invalid_limit"
    assert http.calls == []


def test_success_compacts_results_and_drops_invalid_urls():
    http = FakeHttp({"results": [
        {"title": "T", "url": "https://a.example/x", "content": "S", "engine": "e", "score": 1.5},
        {"title": "Bad", "url": "http:///go/v1/invalid", "content": "drop me"},
    ]})
    result = searxng_search(
        "Juniper Junos RT_FLOW",
        config_value=read_config(SEARXNG_BASE_URL="http://s.x/", SEARXNG_API_KEY="secret"),
        http=http,
    )
    assert result["ok"] is True and result["count"] == 1
    assert result["results"] == [{"title": "T", "url": "https://a.example/x", "snippet": "S", "engine": "e", "score": 1.5}]
    url, kwargs = http.calls[0]
    assert url == "http://s.x/search"  # двойной слэш срезан
    assert kwargs["params"]["format"] == "json"
    assert kwargs["headers"]["Authorization"] == "Bearer secret"


def test_network_failure_is_explicit_not_exception():
    http = FakeHttp(error=TimeoutError())
    result = searxng_search("Juniper Junos", config_value=read_config(), http=http)
    assert result == {"ok": False, "error": "searxng_unavailable", "message": "TimeoutError"}
