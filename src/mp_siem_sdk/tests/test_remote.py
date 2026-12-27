from __future__ import annotations

import base64
import hashlib
from pathlib import Path
import urllib.error

from fastapi.testclient import TestClient
import pytest

from mp_siem_sdk import (
    LocalMpSiemSdk,
    MpEvidenceCase,
    MpGraphArtifact,
    MpRemoteConfig,
    MpReplayReport,
    MpSiemSdk,
    MpSiemSdkConfig,
    MpValidationReport,
    RemoteMpSiemSdk,
    config_from_env,
    get_mp_siem_sdk,
    reset_shared_instances,
)
from mp_siem_sdk.domain.remote import MpGraphArtifactTransport
from mp_siem_sdk.entrypoints.api import create_app


def local_config(root: Path) -> MpSiemSdkConfig:
    normalizer = root / "normalizer-cli"
    rcc = root / "rcc"
    taxonomy = root / "taxonomy.json"
    for path in (normalizer, rcc):
        path.write_bytes(b"")
    taxonomy.write_text("{}", encoding="utf-8")
    kb = root / "kb"
    kb.mkdir()
    return MpSiemSdkConfig(normalizer_cli=normalizer, rcc=rcc, taxonomy=taxonomy, knowledge_base=kb)


def artifact() -> MpGraphArtifact:
    graph = b'{"graph":true}'
    return MpGraphArtifact(
        graph_bytes=graph,
        graph_sha256=hashlib.sha256(graph).hexdigest(),
        formula_sha256="a" * 64,
        config_fingerprint="c" * 64,
        environment_fingerprint="e" * 64,
        automatic_fields=frozenset({"body"}),
    )


class OfficialStub:
    def __init__(self) -> None:
        self.artifact = artifact()
        self.configs: list[MpSiemSdkConfig] = []

    def validate(self, formula, evidence, config):
        self.configs.append(config)
        return MpValidationReport(ok=True, graph_ok=True, replay_ok=True)

    def compile_formula(self, formula, config):
        self.configs.append(config)
        from mp_siem_sdk import MpCompileReport

        return MpCompileReport(ok=True, artifact=self.artifact)

    def replay(self, artifact, evidence, config):
        self.configs.append(config)
        return MpReplayReport(
            ok=True,
            graph_sha256=artifact.graph_sha256,
            formula_sha256=artifact.formula_sha256,
            config_fingerprint=artifact.config_fingerprint,
            environment_fingerprint=artifact.environment_fingerprint,
        )

    def compare(self, replayed, evidence):
        return MpValidationReport(ok=True, graph_ok=True, replay_ok=True)


def execution(profile: str = "mp_siem_28.0") -> dict:
    return MpRemoteConfig(profile=profile).execution().model_dump(mode="json")


def test_remote_client_server_roundtrip_all_operations(tmp_path: Path) -> None:
    official = OfficialStub()
    client = TestClient(create_app(sdk=official, config=local_config(tmp_path), profile="mp_siem_28.0"))
    payloads = []

    def transport(path, payload, timeout):
        payloads.append(payload)
        response = client.post(path, json=payload)
        assert response.status_code == 200, response.text
        return response.json()

    remote = RemoteMpSiemSdk("http://sidecar", transport=transport)
    config = MpRemoteConfig(profile="mp_siem_28.0", max_cases=17)
    evidence = [MpEvidenceCase(case_id="positive", raw="raw")]
    validated = remote.validate("TEXT = 'raw'", evidence, config)
    compiled = remote.compile_formula("TEXT = 'raw'", config)
    assert compiled.artifact is not None
    replayed = remote.replay(compiled.artifact, evidence, config)
    compared = remote.compare(replayed, evidence)

    assert validated.ok and compared.ok
    assert compiled.artifact.graph_bytes == b'{"graph":true}'
    assert compiled.artifact.automatic_fields == frozenset({"body"})
    assert replayed.ok and replayed.graph_sha256 == compiled.artifact.graph_sha256
    assert len(official.configs) == 3
    assert all(isinstance(item, MpSiemSdkConfig) and item.max_cases == 17 for item in official.configs)
    for payload in payloads[:3]:
        assert payload["execution"]["profile"] == "mp_siem_28.0"
        assert payload["execution"]["limits"]["max_cases"] == 17
        assert not {"rcc", "normalizer_cli", "taxonomy", "knowledge_base", "url", "bearer_token"} & set(payload)
    replay_payload = payloads[2]
    assert base64.b64decode(replay_payload["artifact"]["graph_bytes"]) == b'{"graph":true}'


def test_remote_retries_transient_transport_for_compile_and_validate(tmp_path: Path) -> None:
    client = TestClient(create_app(sdk=OfficialStub(), config=local_config(tmp_path), profile="mp_siem_28.0"))
    failures = {"compile": 1, "validate": 1}
    calls = []

    def transport(path, payload, timeout):
        calls.append(path)
        operation = path.rsplit("/", 1)[-1]
        if failures.get(operation, 0):
            failures[operation] -= 1
            raise urllib.error.URLError("temporary sidecar failure")
        response = client.post(path, json=payload)
        assert response.status_code == 200, response.text
        return response.json()

    remote = RemoteMpSiemSdk("http://sidecar", transport=transport)
    config = MpRemoteConfig(profile="mp_siem_28.0", process_retries=2, retry_backoff_seconds=0)
    compiled = remote.compile_formula("TEXT = 'raw'", config)
    validated = remote.validate("TEXT = 'raw'", [MpEvidenceCase(case_id="one", raw="raw")], config)
    assert compiled.ok is True
    assert compiled.attempts == 2
    assert validated.ok is True
    assert validated.attempts["transport"] == 2
    assert calls == ["/v1/compile", "/v1/compile", "/v1/validate", "/v1/validate"]


def test_remote_retry_policy_excludes_permanent_http_failures() -> None:
    from mp_siem_sdk.services.retry import is_retryable_report

    assert not is_retryable_report(MpValidationReport(
        ok=False,
        graph_ok=False,
        replay_ok=False,
        errors=["mp_sdk_process_failed:Unauthorized"],
    ))
    assert not is_retryable_report(MpValidationReport(
        ok=False,
        graph_ok=False,
        replay_ok=False,
        errors=["mp_sdk_process_failed:HTTP_404"],
    ))
    assert is_retryable_report(MpValidationReport(
        ok=False,
        graph_ok=False,
        replay_ok=False,
        errors=["mp_sdk_process_failed:HTTP_503"],
    ))


def test_remote_rejects_malformed_graph_and_profile(tmp_path: Path) -> None:
    config = MpRemoteConfig(profile="mp_siem_28.0")
    graph = MpGraphArtifactTransport.from_artifact(artifact()).model_dump(mode="json")
    graph["graph_bytes"] = "not-base64%%%"

    def malformed(_path, _payload, _timeout):
        return {"ok": True, "artifact": graph}

    failed = RemoteMpSiemSdk("http://sidecar", transport=malformed).compile_formula("formula", config)
    assert not failed.ok
    assert failed.errors[0].startswith("mp_sdk_invalid_output:")

    client = TestClient(create_app(sdk=OfficialStub(), config=local_config(tmp_path), profile="mp_siem_28.0"))

    def transport(path, payload, _timeout):
        return client.post(path, json=payload).json()

    wrong = RemoteMpSiemSdk("http://sidecar", transport=transport).compile_formula(
        "formula", MpRemoteConfig(profile="mp_siem_8.0")
    )
    assert not wrong.ok
    assert wrong.errors == ["mp_sdk_config_invalid:profile_mismatch:mp_siem_8.0"]


def test_remote_config_needs_profile_but_no_local_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MP_SIEM_SDK_URL", "http://sidecar")
    monkeypatch.delenv("MP_SIEM_SDK_PROFILE", raising=False)
    for name in ("MP_SIEM_SDK_RCC", "MP_SIEM_SDK_NORMALIZER_CLI", "MP_SIEM_SDK_TAXONOMY", "MP_SIEM_SDK_KB"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValueError, match="mp_sdk_config_invalid:MP_SIEM_SDK_PROFILE"):
        config_from_env()
    monkeypatch.setenv("MP_SIEM_SDK_PROFILE", "mp_siem_28.0")
    monkeypatch.setenv("MP_SIEM_SDK_PROCESS_RETRIES", "3")
    monkeypatch.setenv("MP_SIEM_SDK_RETRY_BACKOFF_SECONDS", "0.5")
    config = config_from_env()
    assert isinstance(config, MpRemoteConfig)
    assert config.profile == "mp_siem_28.0"
    assert config.process_retries == 3
    assert config.retry_backoff_seconds == 0.5


def test_config_client_mismatch_is_not_fallback(tmp_path: Path) -> None:
    remote_config = MpRemoteConfig(profile="mp_siem_28.0")
    local = LocalMpSiemSdk(MpSiemSdk())
    with pytest.raises(ValueError, match="mp_sdk_config_invalid:remote_config_without_local_execution"):
        local.compile_formula("formula", remote_config)
    remote = RemoteMpSiemSdk("http://sidecar")
    with pytest.raises(ValueError, match="mp_sdk_config_invalid:local_config_with_remote_execution"):
        remote.compile_formula("formula", local_config(tmp_path))


def test_factory_selects_explicit_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    reset_shared_instances()
    monkeypatch.delenv("MP_SIEM_SDK_URL", raising=False)
    assert isinstance(get_mp_siem_sdk(), LocalMpSiemSdk)
    reset_shared_instances()
    monkeypatch.setenv("MP_SIEM_SDK_URL", "http://sidecar")
    assert isinstance(get_mp_siem_sdk(), RemoteMpSiemSdk)
    reset_shared_instances()


def test_bearer_auth_and_readiness(tmp_path: Path) -> None:
    app = create_app(
        sdk=OfficialStub(),
        config=local_config(tmp_path),
        profile="mp_siem_28.0",
        bearer_token="secret",
    )
    client = TestClient(app)
    body = {"execution": execution(), "formula": "TEXT = 'raw'"}
    denied = client.post("/v1/compile", json=body)
    assert denied.status_code == 401
    assert denied.json()["error"] == "mp_sdk_process_failed:Unauthorized"
    allowed = client.post("/v1/compile", json=body, headers={"Authorization": "Bearer secret"})
    assert allowed.status_code == 200
    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["profile"] == "mp_siem_28.0"
    assert ready.json()["external_acceptance"] == "not_run"
