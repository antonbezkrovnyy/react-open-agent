from fastapi.testclient import TestClient
import yaml

from logicore_export.config import Settings
from logicore_export.entrypoints.api import create_app
from logicore_export.errors import ERROR_CATALOG, FormulaSourceError, FormulaSourceModeError


GOOD_FORMULA = "TEXT = '{$a=WORD}'\nmsgid = $a\n"


class StubSource:
    def __init__(self, items=(), error=None):
        self._items = items
        self._error = error

    def latest_formulas(self):
        if self._error is not None:
            raise self._error
        return self._items

    def check_readiness(self):
        if self._error is not None:
            raise self._error


def test_http_downloads_yaml_and_development_report(formula_factory):
    source = StubSource([
        formula_factory("artifact-good", "parser.good", 3, GOOD_FORMULA),
        formula_factory("artifact-bad", "parser.bad", 2, ""),
    ])
    client = TestClient(create_app(Settings(_env_file=None), source=source))

    yaml_response = client.get("/v1/normalization.yml")
    report_response = client.get("/v1/results.json")

    assert yaml_response.status_code == 200
    assert yaml_response.headers["content-disposition"] == 'attachment; filename="normalization.yml"'
    assert yaml_response.headers["content-type"].startswith("application/yaml")
    document = yaml.safe_load(yaml_response.content)
    assert [rule["name"] for rule in document["rules"]] == ["parser.good"]
    assert report_response.status_code == 200
    assert report_response.headers["content-disposition"] == 'attachment; filename="results.json"'
    report = report_response.json()
    assert report["total"] == 2
    assert report["succeeded"] == 1
    assert report["failed"] == 1
    assert report_response.headers["x-source-set-sha256"] == yaml_response.headers["x-source-set-sha256"]


def test_readiness_distinguishes_ready_unsupported_and_unavailable_sources():
    with TestClient(create_app(Settings(_env_file=None), source=StubSource())) as client:
        live = client.get("/health/live")
        ready = client.get("/health/ready")
    assert live.status_code == 200 and live.json() == {"ok": True, "status": "live"}
    assert ready.status_code == 200 and ready.json() == {"ok": True, "status": "ready"}

    unsupported_source = StubSource(error=FormulaSourceModeError("SourceMode"))
    with TestClient(create_app(Settings(_env_file=None), source=unsupported_source)) as client:
        unsupported = client.get("/health/ready")
    assert unsupported.status_code == 503
    assert unsupported.json()["status"] == "unsupported"
    assert unsupported.json()["error"] == "logicore_export_source_unsupported"
    assert "logicore_export_source_unsupported" in ERROR_CATALOG

    unavailable_source = StubSource(error=FormulaSourceError("ConnectError"))
    with TestClient(create_app(Settings(_env_file=None), source=unavailable_source)) as client:
        unavailable = client.get("/health/ready")
    assert unavailable.status_code == 503
    assert unavailable.json()["status"] == "unavailable"
    assert unavailable.json()["error"] == "logicore_export_source_failed"


def test_http_authentication_uses_stable_error(formula_factory):
    source = StubSource([formula_factory("artifact-1", "parser.a", 1, GOOD_FORMULA)])
    client = TestClient(create_app(Settings(_env_file=None, bearer_token="secret"), source=source))

    rejected = client.get("/v1/normalization.yml")
    accepted = client.get("/v1/normalization.yml", headers={"Authorization": "Bearer secret"})

    assert rejected.status_code == 401
    assert rejected.json()["error"] == "logicore_export_api_unauthorized"
    assert "logicore_export_api_unauthorized" in ERROR_CATALOG
    assert accepted.status_code == 200


def test_source_failure_is_sanitized():
    client = TestClient(create_app(
        Settings(_env_file=None),
        source=StubSource(error=FormulaSourceError("ConnectError")),
    ))

    response = client.get("/v1/normalization.yml")

    assert response.status_code == 503
    assert response.json() == {
        "ok": False,
        "error": "logicore_export_source_failed",
        "exception_type": "ConnectError",
    }
    assert "logicore_export_source_failed" in ERROR_CATALOG


def test_unexpected_export_failure_has_stable_error():
    client = TestClient(create_app(
        Settings(_env_file=None),
        source=StubSource(error=RuntimeError("secret internal detail")),
    ))

    response = client.get("/v1/results.json")

    assert response.status_code == 500
    assert response.json() == {
        "ok": False,
        "error": "logicore_export_failed",
        "exception_type": "RuntimeError",
    }
    assert "logicore_export_failed" in ERROR_CATALOG
    assert "secret internal detail" not in response.text
