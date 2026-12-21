"""Standalone HTTP API contracts without invoking a live LLM."""

from fastapi.testclient import TestClient
import pytest

from parser_agent.config import Settings
from parser_agent.entrypoints import api


def settings(**overrides) -> Settings:
    values = {
        "database_url": "postgresql+psycopg://parser:secret@postgres:5432/parser",
        "target_mode": "native",
        "api_worker_enabled": False,
        "api_bearer_token": None,
    }
    return Settings(**(values | overrides))


def record(**overrides) -> dict:
    values = {
        "ingestion_id": "observation-1",
        "raw": "secret raw payload",
        "target_mode": "native",
        "status": "pending",
        "attempts": 0,
        "next_retry_at": None,
        "response": None,
        "error": None,
        "trace_path": "private/path.jsonl",
        "created_at": "2026-12-21T00:00:00+00:00",
        "updated_at": "2026-12-21T00:00:00+00:00",
        "finished_at": None,
    }
    return values | overrides


def client_for(monkeypatch, configured: Settings) -> TestClient:
    monkeypatch.setattr(api.runtime, "ensure_schema", lambda: None)
    return TestClient(api.create_app(configured, worker_enabled=False))


def test_api_requires_explicit_target_mode():
    with pytest.raises(ValueError, match="PARSER_TARGET_MODE is required; choose native or mp"):
        api.create_app(settings(target_mode=None), worker_enabled=False)


def test_submit_and_read_observation_without_exposing_raw_or_trace_path(monkeypatch):
    client = client_for(monkeypatch, settings())
    submitted = []

    def enqueue(raw, *, target_mode):
        submitted.append((raw, target_mode))
        return record()

    monkeypatch.setattr(api.ingest, "enqueue_raw", enqueue)
    monkeypatch.setattr(api.runtime, "get_ingestion", lambda _: record())
    monkeypatch.setattr(api.runtime, "counts", lambda: {"release": 0, "parsers": 0})

    with client:
        response = client.post("/v1/observations", json={"raw": "new raw"})
        assert response.status_code == 200
        body = response.json()
        assert body["target_mode"] == "native"
        assert body["observation"]["ingestion_id"] == "observation-1"
        assert "raw" not in body["observation"]
        assert "trace_path" not in body["observation"]
        assert submitted == [("new raw", "native")]

        fetched = client.get("/v1/observations/observation-1")
        assert fetched.status_code == 200
        assert "raw" not in fetched.json()["observation"]
        assert client.get("/health/ready").status_code == 200


def test_api_token_and_sanitized_config(monkeypatch):
    configured = settings(api_bearer_token="expected", target_mode="mp")
    client = client_for(monkeypatch, configured)
    with client:
        assert client.post("/v1/observations", json={"raw": "x"}).status_code == 401
        response = client.get("/v1/config", headers={"Authorization": "Bearer expected"})
    assert response.status_code == 200
    public = response.json()["settings"]
    assert public["target_mode"] == "mp"
    assert public["database_url"] == "<redacted>"
    assert public["api_bearer_token"] is True


def test_raw_budget_is_enforced_before_enqueue(monkeypatch):
    client = client_for(monkeypatch, settings(max_raw_chars=4))
    monkeypatch.setattr(
        api.ingest,
        "enqueue_raw",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("enqueue must not run")),
    )
    with client:
        response = client.post("/v1/observations", json={"raw": "12345"})
    assert response.status_code == 413
    assert response.json()["detail"]["error"] == "resource_limit:max_raw_chars"


def test_real_persistent_roundtrip_without_worker(postgres_registry):
    configured = Settings.from_env().model_copy(update={"api_worker_enabled": False})
    with TestClient(api.create_app(configured, worker_enabled=False)) as client:
        response = client.post("/v1/observations", json={"raw": "real API database roundtrip"})
        assert response.status_code == 200
        identifier = response.json()["observation"]["ingestion_id"]
        fetched = client.get(f"/v1/observations/{identifier}")
    assert fetched.status_code == 200
    assert fetched.json()["observation"]["status"] == "pending"
    assert fetched.json()["observation"]["target_mode"] == "native"


def test_config_redacts_all_urls_and_query_credentials():
    configured = settings(
        ai_base_url="https://user:ai-secret@example.test/v1?api_key=query-secret",
        embedding_base_url="https://embed-secret@example.test/v1",
        searxng_base_url="http://search-secret@example.test/search",
    )
    public = configured.public_dict()
    assert public["database_url"] == "<redacted>"
    assert public["ai_base_url"] == "<redacted>"
    assert public["embedding_base_url"] == "<redacted>"
    assert public["searxng_base_url"] == "<redacted>"
    for secret in ("secret", "ai-secret", "query-secret", "embed-secret", "search-secret"):
        assert secret not in str(public)


def test_missing_observation_is_a_typed_404(monkeypatch):
    client = client_for(monkeypatch, settings())
    monkeypatch.setattr(api.runtime, "get_ingestion", lambda _: None)
    with client:
        response = client.get("/v1/observations/missing")
    assert response.status_code == 404
    assert response.json()["detail"]["error"] == "ingestion_not_found"
