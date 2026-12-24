import os

from fastapi.testclient import TestClient
import httpx
import pytest

from runtime_gateway.api import create_app
from runtime_gateway.config import Settings
from runtime_gateway.storage import RunStore


pytestmark = pytest.mark.db


def _settings(mode: str) -> Settings:
    return Settings(
        RUNTIME_TAXONOMY_MODE=mode,
        RUNTIME_PARSER_URL="http://parser",
        RUNTIME_NORMALIZATION_URL="http://normalization",
        RUNTIME_TAXONOMY_URL="http://taxonomy",
    )


def _client(mode: str, tmp_path, reports):
    def handler(request):
        assert request.url.path == "/health/ready"
        return httpx.Response(200, json=reports[request.url.host])

    return TestClient(create_app(
        _settings(mode),
        transport=httpx.MockTransport(handler),
        run_store=RunStore(os.environ["RUNTIME_STATE_DATABASE_URL"]),
    ))


@pytest.mark.parametrize(("mode", "agent_mode"), [("factory", "native"), ("mp", "mp")])
def test_readiness_handshake_accepts_matching_pipeline(mode, agent_mode, tmp_path):
    reports = {
        "parser": {"ok": True, "target_mode": agent_mode},
        "normalization": {"ok": True, "target_mode": agent_mode},
        "taxonomy": {"ok": True, "mode": mode, "target_mode": agent_mode},
    }
    with _client(mode, tmp_path, reports) as client:
        response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["upstreams"]["taxonomy"]["mode"] == mode


def test_readiness_rejects_parser_mode_mismatch(tmp_path):
    reports = {
        "parser": {"ok": True, "target_mode": "native"},
        "normalization": {"ok": True, "target_mode": "mp"},
        "taxonomy": {"ok": True, "mode": "mp", "target_mode": "mp"},
    }
    with _client("mp", tmp_path, reports) as client:
        response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["stage"] == "parser"
    assert response.json()["field"] == "target_mode"
    assert response.json()["error"] == "config_mode_mismatch:expected=mp:actual=native"


def test_mp_readiness_rejects_standalone_mapping_only_taxonomy(tmp_path):
    reports = {
        "parser": {"ok": True, "target_mode": "mp"},
        "normalization": {"ok": True, "target_mode": "mp"},
        "taxonomy": {"ok": True, "mode": "mp", "target_mode": "native"},
    }
    with _client("mp", tmp_path, reports) as client:
        response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["stage"] == "taxonomy"
    assert response.json()["field"] == "target_mode"
    assert response.json()["error"] == "config_mode_mismatch:expected=mp:actual=native"
