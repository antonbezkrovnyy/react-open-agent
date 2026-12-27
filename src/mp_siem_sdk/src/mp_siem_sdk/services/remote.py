"""Strict HTTP client for the shared official SDK sidecar."""

from __future__ import annotations

from collections.abc import Callable, Sequence
import http.client
import json
import os
import socket
import time
import urllib.error
import urllib.request

from pydantic import ValidationError

from mp_siem_sdk.domain.models import (
    MpCompileReport,
    MpEvidenceCase,
    MpGraphArtifact,
    MpReplayReport,
    MpValidationReport,
)
from mp_siem_sdk.domain.remote import (
    ExecutionConfig,
    MpCompareRequest,
    MpCompileRequest,
    MpGraphArtifactTransport,
    MpRemoteConfig,
    MpReplayRequest,
    MpValidateRequest,
)
from mp_siem_sdk.services.client import require_remote_config
from mp_siem_sdk.services.retry import is_retryable_report, retry_delay

Transport = Callable[[str, dict[str, object], float], dict[str, object]]


class _RemoteError(ValueError):
    """One sanitized remote transport or response failure."""


class RemoteMpSiemSdk:
    """Call one sidecar without local SDK execution, retries or secret payloads."""

    def __init__(self, base_url: str, *, bearer_token: str = "", transport: Transport | None = None) -> None:
        self._base_url = base_url.rstrip("/")
        if not self._base_url.startswith(("http://", "https://")):
            raise ValueError("mp_sdk_config_invalid:MP_SIEM_SDK_URL")
        self._bearer_token = bearer_token
        self._transport = transport

    @classmethod
    def from_env(cls) -> "RemoteMpSiemSdk":
        """Bind remote transport only from explicit controller environment."""
        url = os.getenv("MP_SIEM_SDK_URL", "")
        if not url:
            raise ValueError("mp_sdk_config_invalid:missing_env:MP_SIEM_SDK_URL")
        return cls(url, bearer_token=os.getenv("MP_SIEM_SDK_API_BEARER_TOKEN", ""))

    def _request(self, path: str, payload: dict[str, object], timeout: float) -> dict[str, object]:
        try:
            if self._transport is not None:
                result = self._transport(path, payload, timeout)
            else:
                headers = {"Content-Type": "application/json", "Accept": "application/json"}
                if self._bearer_token:
                    headers["Authorization"] = f"Bearer {self._bearer_token}"
                request = urllib.request.Request(
                    f"{self._base_url}{path}",
                    data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=timeout) as response:
                    result = json.loads(response.read().decode("utf-8"))
            if not isinstance(result, dict):
                raise _RemoteError("mp_sdk_invalid_output:remote_response_shape")
            return result
        except _RemoteError:
            raise
        except urllib.error.HTTPError as error:
            code = f"mp_sdk_process_failed:HTTP_{error.code}"
            try:
                body = json.loads(error.read(64_000).decode("utf-8"))
                candidate = body.get("error") if isinstance(body, dict) else None
                if isinstance(candidate, str) and candidate.startswith("mp_sdk_"):
                    code = candidate
            except (UnicodeDecodeError, json.JSONDecodeError):
                pass
            raise _RemoteError(code) from error
        except (urllib.error.URLError, http.client.HTTPException) as error:
            if isinstance(getattr(error, "reason", None), socket.timeout):
                raise _RemoteError("mp_sdk_timeout:remote") from error
            raise _RemoteError(f"mp_sdk_process_failed:{type(error).__name__}") from error
        except (socket.timeout, TimeoutError) as error:
            raise _RemoteError("mp_sdk_timeout:remote") from error
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise _RemoteError("mp_sdk_invalid_output:remote_json") from error
        except (TypeError, ValueError) as error:
            if isinstance(error, _RemoteError):
                raise
            raise _RemoteError("mp_sdk_invalid_output:remote_response") from error

    @staticmethod
    def _parse_error(error: ValueError) -> str:
        code = str(error)
        return code if code.startswith("mp_sdk_") else "mp_sdk_invalid_output:remote_response"

    @staticmethod
    def _timeout(config: MpRemoteConfig) -> float:
        return config.overall_timeout_seconds + 5.0

    def _retry(self, config: MpRemoteConfig, operation):
        """Retry transient sidecar calls within the same bounded remote deadline."""
        deadline = time.monotonic() + self._timeout(config)
        attempts = 0
        while True:
            attempts += 1
            remaining = deadline - time.monotonic()
            remaining = max(remaining, 1e-9)
            report = operation(remaining)
            if report.ok or attempts > config.process_retries or not is_retryable_report(report):
                if attempts > 1:
                    if isinstance(report, MpValidationReport):
                        report = report.model_copy(update={"attempts": {**report.attempts, "transport": attempts}})
                    else:
                        report = report.model_copy(update={"attempts": max(report.attempts, attempts)})
                return report
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return report
            time.sleep(min(retry_delay(attempts, config.retry_backoff_seconds), remaining))
            if deadline - time.monotonic() <= 0:
                return report

    @staticmethod
    def _validation_failure(code: str, *, graph_ok: bool = False) -> MpValidationReport:
        return MpValidationReport(ok=False, graph_ok=graph_ok, replay_ok=False, errors=[code])

    def validate(
        self,
        formula: str,
        evidence: Sequence[MpEvidenceCase],
        config: ExecutionConfig,
    ) -> MpValidationReport:
        remote = require_remote_config(config)
        return self._retry(remote, lambda timeout: self._validate_once(formula, evidence, remote, timeout))

    def _validate_once(
        self,
        formula: str,
        evidence: Sequence[MpEvidenceCase],
        remote: MpRemoteConfig,
        timeout: float,
    ) -> MpValidationReport:
        request = MpValidateRequest(
            execution=remote.execution(),
            formula=formula,
            evidence=list(evidence),
        )
        try:
            payload = self._request("/v1/validate", request.model_dump(mode="json"), timeout)
            return MpValidationReport.model_validate(payload)
        except (ValueError, ValidationError) as error:
            return self._validation_failure(self._parse_error(error))

    def compile_formula(self, formula: str, config: ExecutionConfig) -> MpCompileReport:
        remote = require_remote_config(config)
        return self._retry(remote, lambda timeout: self._compile_once(formula, remote, timeout))

    def _compile_once(self, formula: str, remote: MpRemoteConfig, timeout: float) -> MpCompileReport:
        request = MpCompileRequest(execution=remote.execution(), formula=formula)
        try:
            payload = self._request("/v1/compile", request.model_dump(mode="json"), timeout)
            artifact = payload.get("artifact")
            if isinstance(artifact, dict) and isinstance(artifact.get("graph_bytes"), str):
                transport = MpGraphArtifactTransport.model_validate(artifact)
                artifact["graph_bytes"] = transport.to_artifact().graph_bytes
            return MpCompileReport.model_validate(payload)
        except (ValueError, ValidationError) as error:
            return MpCompileReport(ok=False, errors=[self._parse_error(error)])

    def replay(
        self,
        artifact: MpGraphArtifact,
        evidence: Sequence[MpEvidenceCase],
        config: ExecutionConfig,
    ) -> MpReplayReport:
        remote = require_remote_config(config)
        return self._retry(remote, lambda timeout: self._replay_once(artifact, evidence, remote, timeout))

    def _replay_once(
        self,
        artifact: MpGraphArtifact,
        evidence: Sequence[MpEvidenceCase],
        remote: MpRemoteConfig,
        timeout: float,
    ) -> MpReplayReport:
        request = MpReplayRequest(
            execution=remote.execution(),
            artifact=MpGraphArtifactTransport.from_artifact(artifact),
            evidence=list(evidence),
        )
        try:
            payload = self._request("/v1/replay", request.model_dump(mode="json"), timeout)
            return MpReplayReport.model_validate(payload)
        except (ValueError, ValidationError) as error:
            return MpReplayReport(
                ok=False,
                graph_sha256=artifact.graph_sha256,
                formula_sha256=artifact.formula_sha256,
                config_fingerprint=artifact.config_fingerprint,
                environment_fingerprint=artifact.environment_fingerprint,
                errors=[self._parse_error(error)],
            )

    def compare(self, replayed: MpReplayReport, evidence: Sequence[MpEvidenceCase]) -> MpValidationReport:
        request = MpCompareRequest(replayed=replayed, evidence=list(evidence))
        try:
            payload = self._request("/v1/compare", request.model_dump(mode="json"), 35.0)
            return MpValidationReport.model_validate(payload)
        except (ValueError, ValidationError) as error:
            return self._validation_failure(self._parse_error(error), graph_ok=True)

    def clear_cache(self) -> None:
        """Local test reset never clears caches shared by other sidecar consumers."""
