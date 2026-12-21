from types import SimpleNamespace

from fastapi.testclient import TestClient

from web.server import main


class RefreshService:
    def __init__(self):
        self.snapshot = SimpleNamespace(version=1)
        self.refreshes = 0

    def refresh(self):
        self.refreshes += 1

    def connect(self, database_url):
        return {"current": database_url}


def test_parser_publish_invalidates_parser_and_normalization_snapshots(monkeypatch):
    parser = RefreshService()
    normalization = RefreshService()
    monkeypatch.setattr(main.registry_tools, "publish_draft", SimpleNamespace(
        invoke=lambda payload: {"ok": True, "draft_id": payload["draft_id"], "version": 2},
    ))
    client = TestClient(main.create_app(parser, normalization))

    result = client.post("/api/drafts/d1/publish")
    assert result.status_code == 200
    assert result.json()["version"] == 2
    assert parser.refreshes == 1
    assert normalization.refreshes == 1


def test_failed_publish_does_not_invalidate_or_claim_refresh(monkeypatch):
    parser = RefreshService()
    normalization = RefreshService()
    monkeypatch.setattr(main.registry_tools, "publish_draft", SimpleNamespace(
        invoke=lambda _payload: {"ok": False, "error": "registry_validation_failed"},
    ))
    client = TestClient(main.create_app(parser, normalization))

    assert client.post("/api/drafts/broken/publish").json()["ok"] is False
    assert parser.refreshes == 0
    assert normalization.refreshes == 0


def test_connect_invalidates_normalization_parser_snapshot():
    parser = RefreshService()
    normalization = RefreshService()
    client = TestClient(main.create_app(parser, normalization))

    result = client.post("/api/connections", json={"database_url": "postgresql+psycopg://parser:test/parser_test"})
    assert result.status_code == 200
    assert parser.refreshes == 0  # RegistryService.connect owns its own refresh in production.
    assert normalization.refreshes == 1
