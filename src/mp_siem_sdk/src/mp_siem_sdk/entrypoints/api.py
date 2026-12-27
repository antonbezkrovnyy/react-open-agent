"""Bounded HTTP-only sidecar for official MP SIEM compile/replay/compare."""

from __future__ import annotations

import hmac
import json
import os
from pathlib import Path
import threading

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from mp_siem_sdk.domain.models import (
    MpCompileReport,
    MpGraphArtifact,
    MpReplayReport,
    MpSiemSdkConfig,
    MpValidationReport,
)
from mp_siem_sdk.domain.remote import (
    MpCompareRequest,
    MpCompileRequest,
    MpGraphArtifactTransport,
    MpProfile,
    MpRemoteExecution,
    MpReplayRequest,
    MpValidateRequest,
)
from mp_siem_sdk.services.config import config_from_env
from mp_siem_sdk.services.validate import MpSiemSdk


def create_app(
    *,
    sdk: MpSiemSdk | None = None,
    config: MpSiemSdkConfig | None = None,
    profile: MpProfile | None = None,
    bearer_token: str | None = None,
) -> FastAPI:
    """Create one single-profile sidecar; callers never supply server-side paths."""
    app = FastAPI(title="MP SIEM SDK sidecar", version="0.1.0")
    official = sdk or MpSiemSdk()
    process_lock = threading.RLock()
    active_profile = profile or os.getenv("MP_SIEM_SDK_PROFILE", "")
    expected_token = bearer_token if bearer_token is not None else os.getenv("MP_SIEM_SDK_API_BEARER_TOKEN", "")

    def local_config(execution: MpRemoteExecution) -> MpSiemSdkConfig:
        if execution.profile != active_profile:
            raise ValueError(f"mp_sdk_config_invalid:profile_mismatch:{execution.profile}")
        base = config or config_from_env()
        if not isinstance(base, MpSiemSdkConfig):
            raise ValueError("mp_sdk_config_invalid:sidecar_remote_config")
        return base.model_copy(update=execution.limits.model_dump())

    async def authorize(request: Request) -> None:
        if expected_token:
            supplied = request.headers.get("Authorization", "")
            expected = f"Bearer {expected_token}"
            if not hmac.compare_digest(supplied, expected):
                raise HTTPException(status_code=401, detail="mp_sdk_process_failed:Unauthorized")

    def validation_failure(error: ValueError, *, graph_ok: bool = False) -> MpValidationReport:
        return MpValidationReport(ok=False, graph_ok=graph_ok, replay_ok=False, errors=[str(error)])

    @app.get("/health/ready")
    def ready() -> JSONResponse:
        try:
            if active_profile not in ("mp_siem_8.0", "mp_siem_28.0"):
                raise ValueError("mp_sdk_config_invalid:MP_SIEM_SDK_PROFILE")
            base = config or config_from_env()
            if not isinstance(base, MpSiemSdkConfig):
                raise ValueError("mp_sdk_config_invalid:sidecar_remote_config")
            required = [base.normalizer_cli, base.rcc, base.taxonomy]
            missing = [str(path) for path in required if not path.is_file()]
            if not base.knowledge_base.is_dir():
                missing.append(str(base.knowledge_base))
            if missing:
                raise ValueError("mp_sdk_config_invalid:official_files_unavailable")
            manifest_path = Path(os.getenv("MP_SIEM_SDK_MANIFEST", "/opt/mp-siem/sdk-baked/manifest.json"))
            manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
            return JSONResponse({
                "ok": True,
                "status": "ready",
                "profile": active_profile,
                "manifest": manifest,
                "external_acceptance": "not_run",
            })
        except (OSError, ValueError, json.JSONDecodeError) as error:
            return JSONResponse(status_code=503, content={"ok": False, "error": str(error)})

    @app.post("/v1/validate", dependencies=[Depends(authorize)])
    def validate(request: MpValidateRequest) -> dict:
        try:
            with process_lock:
                return official.validate(request.formula, request.evidence, local_config(request.execution)).model_dump(
                    mode="json"
                )
        except ValueError as error:
            return validation_failure(error).model_dump(mode="json")

    @app.post("/v1/compile", dependencies=[Depends(authorize)])
    def compile_formula(request: MpCompileRequest) -> dict:
        try:
            with process_lock:
                report = official.compile_formula(request.formula, local_config(request.execution))
        except ValueError as error:
            report = MpCompileReport(ok=False, errors=[str(error)])
        payload = report.model_dump(mode="json")
        if report.artifact is not None:
            payload["artifact"]["graph_bytes"] = MpGraphArtifactTransport.from_artifact(report.artifact).graph_bytes
        return payload

    @app.post("/v1/replay", dependencies=[Depends(authorize)])
    def replay(request: MpReplayRequest) -> dict:
        artifact: MpGraphArtifact | None = None
        try:
            artifact = request.artifact.to_artifact()
            with process_lock:
                return official.replay(artifact, request.evidence, local_config(request.execution)).model_dump(mode="json")
        except ValueError as error:
            report = MpReplayReport(
                ok=False,
                graph_sha256=request.artifact.graph_sha256,
                formula_sha256=request.artifact.formula_sha256,
                config_fingerprint=request.artifact.config_fingerprint,
                environment_fingerprint=request.artifact.environment_fingerprint,
                errors=[str(error)],
            )
            if artifact is not None:
                report.config_fingerprint = artifact.config_fingerprint
                report.environment_fingerprint = artifact.environment_fingerprint
            return report.model_dump(mode="json")

    @app.post("/v1/compare", dependencies=[Depends(authorize)])
    def compare(request: MpCompareRequest) -> dict:
        try:
            return official.compare(request.replayed, request.evidence).model_dump(mode="json")
        except ValueError as error:
            return validation_failure(error, graph_ok=True).model_dump(mode="json")

    @app.exception_handler(HTTPException)
    async def typed_http_error(_request: Request, error: HTTPException) -> JSONResponse:
        return JSONResponse(status_code=error.status_code, content={"error": str(error.detail)})

    @app.exception_handler(ValueError)
    async def typed_value_error(_request: Request, error: ValueError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"error": str(error)})

    @app.exception_handler(Exception)
    async def sanitized_internal_error(_request: Request, _error: Exception) -> JSONResponse:
        return JSONResponse(status_code=500, content={"error": "mp_sdk_process_failed:InternalError"})

    return app


def main() -> None:
    """Run the optional HTTP sidecar; agent packages do not install this extra by default."""
    import uvicorn

    uvicorn.run(
        create_app(),
        host=os.getenv("MP_SIEM_SDK_API_HOST", "127.0.0.1"),
        port=int(os.getenv("MP_SIEM_SDK_API_PORT", "8870")),
    )


if __name__ == "__main__":
    main()
