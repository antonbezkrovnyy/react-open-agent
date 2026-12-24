"""One HTTP input for deterministic Parser → Normalization → Taxonomy execution."""

from contextlib import asynccontextmanager
from contextvars import ContextVar
import hmac
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, Request, status
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import httpx
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints
import uvicorn

from .config import Settings
from .storage import RunStore


_RUNTIME_RUN_ID: ContextVar[str | None] = ContextVar("runtime_run_id", default=None)
_CURRENT_STAGE: ContextVar[str | None] = ContextVar("runtime_stage", default=None)


NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
_FACTORY_METADATA_FIELDS = ("record_id", "tenant_id", "received_timestamp", "raw_reference")


class ProcessRequest(BaseModel):
    """One RAW observation and the desired deterministic pipeline boundary."""

    model_config = ConfigDict(extra="forbid")

    raw: str = Field(min_length=1, description="One raw log message to parse and normalize")
    parser_id: str | None = Field(default=None, min_length=1, description="Optional exact parser; default is global dispatch")
    context: dict = Field(default_factory=dict, description="Timezone, reference time and rollover context")
    target: Literal["normalized", "event"] = Field(
        default="event",
        description="Stop at canonical normalized fields or continue to the taxonomy event",
    )
    include_trace: bool = Field(default=False, description="Include complete upstream stage payloads and parser trace")
    authoring: Literal["never", "auto"] = Field(
        default="auto",
        description="Auto researches missing parser, profile, mapping or proven semantic input through owning gates",
    )
    record_id: UUID | None = Field(default=None, description="Required Factory record identifier; unused by MP")
    tenant_id: UUID | NonBlank | None = Field(default=None, description="Required Factory tenant boundary; unused by MP")
    received_timestamp: AwareDatetime | None = Field(
        default=None,
        description="Required offset-aware Factory log-manager receipt timestamp; unused by MP",
    )
    raw_reference: NonBlank | None = Field(
        default=None,
        description="Required Factory immutable original-record reference; unused by MP",
    )
    persist: Literal["none", "runtime"] = Field(
        default="none",
        description="Explicit Factory event-only archive/Core persistence; default issues no persistence calls",
    )


class UpstreamError(Exception):
    """An HTTP or contract failure at one explicitly identified pipeline stage."""

    def __init__(self, status_code: int, detail: dict):
        super().__init__(str(detail.get("error", "upstream_failed")))
        self.status_code = status_code
        self.detail = detail


class RequirementPending(Exception):
    """A durable reverse requirement needs a later execute resume, not a blind retry."""

    def __init__(self, detail: dict):
        super().__init__(str(detail.get("error", "normalization_requirement_pending")))
        self.detail = detail


def create_app(
    settings: Settings | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
    run_store: RunStore | None = None,
) -> FastAPI:
    settings = settings or Settings()
    runs = run_store or RunStore(settings.state_database_url)
    headers = {}
    if settings.upstream_bearer_token:
        headers["Authorization"] = f"Bearer {settings.upstream_bearer_token}"
    client = httpx.Client(
        timeout=settings.timeout_seconds,
        headers=headers,
        transport=transport,
    )
    bearer = HTTPBearer(auto_error=False)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        runs.list_runs(limit=1)
        try:
            yield
        finally:
            client.close()

    app = FastAPI(
        title="Log Runtime Gateway",
        version="1.0.0",
        lifespan=lifespan,
        description="Synchronous RAW → captures → normalized fields → taxonomy event pipeline.",
    )

    @app.exception_handler(UpstreamError)
    async def upstream_error(_: Request, error: UpstreamError) -> JSONResponse:
        runtime_run_id = _RUNTIME_RUN_ID.get()
        if runtime_run_id is not None:
            error.detail["runtime_run_id"] = runtime_run_id
        return JSONResponse(status_code=error.status_code, content=error.detail)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(http_request: Request, error: RequestValidationError) -> Response:
        metadata_fields = sorted({
            str(part)
            for item in error.errors()
            for part in item.get("loc", ())
            if part in _FACTORY_METADATA_FIELDS
        })
        if (
            settings.taxonomy_mode == "factory"
            and http_request.url.path == "/v1/process"
            and metadata_fields
        ):
            runtime_run_id = runs.create_run(
                "invalid factory record metadata",
                target="event",
                authoring="never",
            )
            detail = {
                "ok": False,
                "stage": "gateway",
                "error": "factory_record_metadata_invalid",
                "fields": metadata_fields,
                "runtime_run_id": runtime_run_id,
            }
            runs.finish_run(runtime_run_id, status="failed", error=detail)
            return JSONResponse(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, content=detail)
        return await request_validation_exception_handler(http_request, error)

    def authorize(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> None:
        expected = settings.bearer_token
        if expected and (
            credentials is None
            or credentials.scheme.lower() != "bearer"
            or not hmac.compare_digest(credentials.credentials, expected)
        ):
            raise UpstreamError(
                status.HTTP_401_UNAUTHORIZED,
                {"ok": False, "stage": "gateway", "error": "api_unauthorized"},
            )

    def require_mp_taxonomy() -> None:
        if settings.taxonomy_mode == "factory":
            raise UpstreamError(
                status.HTTP_409_CONFLICT,
                {
                    "ok": False,
                    "stage": "gateway",
                    "error": "config_mode_mismatch:expected=mp:actual=factory",
                },
            )

    def require_factory_taxonomy() -> None:
        if settings.taxonomy_mode != "factory":
            raise UpstreamError(
                status.HTTP_409_CONFLICT,
                {
                    "ok": False,
                    "stage": "gateway",
                    "error": "config_mode_mismatch:expected=factory:actual=mp",
                },
            )

    def request(
        method: str,
        stage: str,
        base_url: str,
        path: str,
        payload: dict | None = None,
        timeout_seconds: float | None = None,
        correlation_id: str | None = None,
        track_stage: bool = True,
    ) -> dict:
        runtime_run_id = correlation_id or _RUNTIME_RUN_ID.get()
        if track_stage and runtime_run_id is not None:
            _CURRENT_STAGE.set(stage)
            runs.start_stage(runtime_run_id, stage)
        request_headers = {"X-Runtime-Run-Id": runtime_run_id} if runtime_run_id is not None else None
        try:
            response = client.request(
                method,
                f"{base_url.rstrip('/')}{path}",
                json=payload,
                headers=request_headers,
                timeout=timeout_seconds or settings.timeout_seconds,
            )
        except httpx.HTTPError as error:
            if track_stage and runtime_run_id is not None:
                runs.fail_stage(
                    runtime_run_id,
                    stage,
                    {"error": "upstream_unavailable", "stage": stage, "exception_type": type(error).__name__},
                )
            raise UpstreamError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                {
                    "ok": False,
                    "stage": stage,
                    "error": "upstream_unavailable",
                    "exception_type": type(error).__name__,
                },
            ) from error
        try:
            body = response.json()
        except ValueError as error:
            if track_stage and runtime_run_id is not None:
                runs.fail_stage(runtime_run_id, stage, {"error": "upstream_invalid_response", "stage": stage})
            raise UpstreamError(
                status.HTTP_502_BAD_GATEWAY,
                {"ok": False, "stage": stage, "error": "upstream_invalid_response"},
            ) from error
        if not isinstance(body, dict):
            if track_stage and runtime_run_id is not None:
                runs.fail_stage(runtime_run_id, stage, {"error": "upstream_invalid_response", "stage": stage})
            raise UpstreamError(
                status.HTTP_502_BAD_GATEWAY,
                {"ok": False, "stage": stage, "error": "upstream_invalid_response"},
            )
        if response.is_error:
            upstream_status = response.status_code
            if track_stage and runtime_run_id is not None:
                runs.fail_stage(
                    runtime_run_id,
                    stage,
                    {"error": "upstream_request_failed", "stage": stage, "upstream_status": upstream_status},
                )
            response_status = (
                upstream_status
                if upstream_status in {400, 404, 409, 413, 422, 429}
                else status.HTTP_503_SERVICE_UNAVAILABLE
            )
            raise UpstreamError(
                response_status,
                {
                    "ok": False,
                    "stage": stage,
                    "error": "upstream_request_failed",
                    "upstream_status": upstream_status,
                    "upstream": body,
                },
            )
        return body

    def download(stage: str, base_url: str, path: str) -> Response:
        runtime_run_id = _RUNTIME_RUN_ID.get()
        request_headers = {"X-Runtime-Run-Id": runtime_run_id} if runtime_run_id is not None else None
        try:
            response = client.get(
                f"{base_url.rstrip('/')}{path}",
                headers=request_headers,
                timeout=settings.timeout_seconds,
            )
        except httpx.HTTPError as error:
            raise UpstreamError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                {
                    "ok": False,
                    "stage": stage,
                    "error": "upstream_unavailable",
                    "exception_type": type(error).__name__,
                },
            ) from error
        if response.is_error:
            try:
                body = response.json()
            except ValueError:
                body = {}
            upstream_status = response.status_code
            response_status = (
                upstream_status
                if upstream_status in {400, 404, 409, 413, 422, 429}
                else status.HTTP_503_SERVICE_UNAVAILABLE
            )
            raise UpstreamError(
                response_status,
                {
                    "ok": False,
                    "stage": stage,
                    "error": "upstream_request_failed",
                    "upstream_status": upstream_status,
                    "upstream": body if isinstance(body, dict) else {},
                },
            )
        headers = {
            key: response.headers[key]
            for key in ("content-disposition", "x-artifact-sha256")
            if key in response.headers
        }
        return Response(
            content=response.content,
            media_type=response.headers.get("content-type", "application/octet-stream"),
            headers=headers,
        )

    def require_ok(stage: str, body: dict) -> None:
        runtime_run_id = _RUNTIME_RUN_ID.get()
        if body.get("ok") is True:
            if runtime_run_id is not None:
                runs.complete_stage(runtime_run_id, stage, body)
            return
        if runtime_run_id is not None:
            runs.fail_stage(runtime_run_id, stage, body)
        errors = body.get("errors")
        error = body.get("error")
        if not error and isinstance(errors, list) and errors and isinstance(errors[0], str):
            error = errors[0]
        raise UpstreamError(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {
                "ok": False,
                "stage": stage,
                "error": error or f"{stage}_failed",
                "details": body,
            },
        )

    def has_error(body: dict, code: str) -> bool:
        if body.get("error") == code:
            return True
        errors = body.get("errors")
        return isinstance(errors, list) and any(
            isinstance(error, str) and (error == code or error.startswith(f"{code}:"))
            for error in errors
        )

    def has_only_errors(body: dict, prefix: str) -> bool:
        errors = body.get("errors")
        return isinstance(errors, list) and bool(errors) and all(
            isinstance(error, str) and error.startswith(prefix)
            for error in errors
        )

    def nested(stage: str, body: dict, key: str) -> dict:
        value = body.get(key)
        if not isinstance(value, dict):
            runtime_run_id = _RUNTIME_RUN_ID.get()
            if runtime_run_id is not None:
                runs.fail_stage(runtime_run_id, stage, {"error": "upstream_invalid_response", "stage": stage})
            raise UpstreamError(
                status.HTTP_502_BAD_GATEWAY,
                {"ok": False, "stage": stage, "error": "upstream_invalid_response", "details": body},
            )
        return value

    def authoring_summary(stage: str, body: dict) -> dict:
        response = body.get("response")
        decision = body.get("decision")
        if decision is None and isinstance(response, dict):
            decision = response.get("decision")
        summary = {
            "stage": stage,
            "decision": decision,
            "case_id": body.get("case_id"),
            "research_id": body.get("research_id"),
            "active_release": body.get("active_release"),
            "open_feedback": body.get("open_feedback"),
        }
        if body.get("requirement_id") is not None:
            summary["requirement_id"] = body["requirement_id"]
        if body.get("mp_artifact") is not None:
            summary["mp_artifact"] = body["mp_artifact"]
        return summary

    @app.get("/health/live")
    def live() -> dict:
        return {"ok": True, "service": "runtime-gateway"}

    @app.get("/health/ready")
    def ready() -> dict:
        reports = {}
        for stage, url in (
            ("parser", settings.parser_url),
            ("normalization", settings.normalization_url),
            ("taxonomy", settings.taxonomy_url),
        ):
            report = request("GET", stage, url, "/health/ready")
            if report.get("ok") is not True:
                raise UpstreamError(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    {"ok": False, "stage": stage, "error": "upstream_not_ready", "details": report},
                )
            reports[stage] = report

        expected_agent_mode = "mp" if settings.taxonomy_mode == "mp" else "native"

        def require_mode(stage: str, field: str, expected: str, actual: object) -> None:
            if actual != expected:
                raise UpstreamError(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    {
                        "ok": False,
                        "stage": stage,
                        "field": field,
                        "error": f"config_mode_mismatch:expected={expected}:actual={actual}",
                    },
                )

        for stage in ("parser", "normalization"):
            require_mode(stage, "target_mode", expected_agent_mode, reports[stage].get("target_mode"))
        require_mode("taxonomy", "mode", settings.taxonomy_mode, reports["taxonomy"].get("mode"))
        require_mode(
            "taxonomy",
            "target_mode",
            expected_agent_mode,
            reports["taxonomy"].get("target_mode"),
        )
        return {"ok": True, "service": "runtime-gateway", "upstreams": reports}

    def require_persist_mode(input: ProcessRequest) -> None:
        if input.persist == "none":
            return
        if input.target != "event":
            raise UpstreamError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                {"ok": False, "stage": "gateway", "error": "persist_runtime_requires_event"},
            )
        if settings.taxonomy_mode != "factory":
            raise UpstreamError(
                status.HTTP_409_CONFLICT,
                {"ok": False, "stage": "gateway", "error": "persist_runtime_requires_factory"},
            )

    def require_factory_metadata(input: ProcessRequest) -> None:
        if settings.taxonomy_mode != "factory":
            return
        values = {
            "record_id": input.record_id,
            "tenant_id": input.tenant_id,
            "received_timestamp": input.received_timestamp,
            "raw_reference": input.raw_reference,
        }
        missing = [name for name in _FACTORY_METADATA_FIELDS if values[name] is None]
        if missing:
            raise UpstreamError(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                {
                    "ok": False,
                    "stage": "gateway",
                    "error": "factory_record_metadata_required",
                    "fields": missing,
                },
            )

    def process_untracked(input: ProcessRequest, *, replay_only: bool = False) -> dict:
        require_persist_mode(input)
        require_factory_metadata(input)
        authoring_stages = []
        parsed = request(
            "POST",
            "parser",
            settings.parser_url,
            "/v1/parse",
            {"raw": input.raw, "parser_id": input.parser_id},
        )
        if (
            parsed.get("ok") is not True
            and input.authoring == "auto"
            and not replay_only
            and has_error(parsed, "no_parser_matched")
        ):
            researched = request(
                "POST",
                "parser_authoring",
                settings.parser_url,
                "/v1/research",
                {"raw": input.raw, "diagnosis": parsed.get("diagnosis")},
                timeout_seconds=settings.authoring_timeout_seconds,
            )
            require_ok("parser_authoring", researched)
            parsed = nested("parser_authoring", researched, "parser")
            authoring_stages.append(authoring_summary("parser", researched))
        require_ok("parser", parsed)
        parser_id = parsed.get("parser_id")
        parser_release = parsed.get("parser_release")
        if not isinstance(parser_id, str) or not isinstance(parser_release, int):
            raise UpstreamError(
                status.HTTP_502_BAD_GATEWAY,
                {"ok": False, "stage": "parser", "error": "upstream_invalid_response", "details": parsed},
            )
        normalized = request(
            "POST",
            "normalization",
            settings.normalization_url,
            "/v1/normalize",
            {
                "raw": input.raw,
                "parser_id": parser_id,
                "context": input.context,
                "parser_release": parser_release,
                "captures": parsed.get("captures", {}),
                "trace": parsed.get("trace", []),
            },
        )
        if (
            normalized.get("ok") is not True
            and input.authoring == "auto"
            and not replay_only
            and has_error(normalized, "normalization_profile_not_found")
        ):
            researched = request(
                "POST",
                "normalization_authoring",
                settings.normalization_url,
                "/v1/research",
                {
                    "raw": input.raw,
                    "parser_id": parser_id,
                    "context": input.context,
                    "parser_release": parser_release,
                },
                timeout_seconds=settings.authoring_timeout_seconds,
            )
            require_ok("normalization_authoring", researched)
            normalized = nested("normalization_authoring", researched, "normalization")
            authoring_stages.append(authoring_summary("normalization", researched))
        require_ok("normalization", normalized)
        normalization_release = normalized.get("normalization_release")
        if normalized.get("parser_release") != parser_release or not isinstance(normalization_release, int):
            raise UpstreamError(
                status.HTTP_502_BAD_GATEWAY,
                {
                    "ok": False,
                    "stage": "normalization",
                    "error": "upstream_invalid_response",
                    "details": normalized,
                },
            )
        result: dict = {
            "ok": True,
            "target": input.target,
            "parser_id": parser_id,
            "captures": parsed.get("captures", {}),
            "normalized": normalized.get("normalized", {}),
            "unused_captures": normalized.get("unused_captures", {}),
            "lineage": {"normalization": normalized.get("lineage", [])},
            "releases": {
                "parser": parser_release,
                "normalization": normalization_release,
            },
            "authoring": {"mode": input.authoring, "stages": authoring_stages},
        }
        mapped = None
        mp_artifact = None
        if input.target == "event":
            normalization_input = {
                key: value
                for key, value in normalized.items()
                if key not in {"parser_release", "normalization_release", "runtime_run_id"}
            }
            map_payload = {
                "normalization": normalization_input,
                "parser_release": parser_release,
                "normalization_release": normalization_release,
            }
            if settings.taxonomy_mode == "factory":
                map_payload.update(input.model_dump(mode="json", include=set(_FACTORY_METADATA_FIELDS)))
            mapped = request(
                "POST",
                "taxonomy",
                settings.taxonomy_url,
                "/v1/map",
                map_payload,
            )
            semantic_errors = (
                has_only_errors(mapped, "missing_required_field:")
                if settings.taxonomy_mode == "mp"
                else has_only_errors(mapped, "factory_module_incomplete:")
            )
            if (
                settings.taxonomy_mode in {"mp", "factory"}
                and mapped.get("ok") is not True
                and input.authoring == "auto"
                and not replay_only
                and semantic_errors
            ):
                discovered = request(
                    "POST",
                    "taxonomy_requirement",
                    settings.taxonomy_url,
                    "/v1/requirements/discover",
                    map_payload,
                )
                capabilities = discovered.get("capabilities")
                if discovered.get("ok") is True and isinstance(capabilities, list) and capabilities:
                    taxonomy_release = (
                        mapped.get("taxonomy_release")
                        if settings.taxonomy_mode == "mp"
                        else ((mapped.get("result") or {}).get("releases") or {}).get("factory_release")
                    )
                    if not isinstance(taxonomy_release, int):
                        raise UpstreamError(
                            status.HTTP_502_BAD_GATEWAY,
                            {
                                "ok": False,
                                "stage": "taxonomy",
                                "error": "upstream_invalid_response",
                                "details": mapped,
                            },
                        )
                    requirement_payload = {
                        "causation_ids": [],
                        "parser_id": parser_id,
                        "capabilities": capabilities,
                        "blocking": True,
                        "base_parser_release": parser_release,
                        "base_normalization_release": normalization_release,
                        "base_taxonomy_release": taxonomy_release,
                    }
                    if settings.taxonomy_mode == "factory":
                        requirement_payload["factory_record"] = input.model_dump(
                            mode="json",
                            include=set(_FACTORY_METADATA_FIELDS),
                        )
                    created = request(
                        "POST",
                        "taxonomy_requirement",
                        settings.taxonomy_url,
                        "/v1/requirements",
                        requirement_payload,
                        timeout_seconds=settings.authoring_timeout_seconds,
                    )
                    require_ok("taxonomy_requirement", created)
                    requirement = nested("taxonomy_requirement", created, "requirement")
                    requirement_id = requirement.get("requirement_id")
                    revision = requirement.get("revision")
                    if not isinstance(requirement_id, str) or not isinstance(revision, int):
                        raise UpstreamError(
                            status.HTTP_502_BAD_GATEWAY,
                            {
                                "ok": False,
                                "stage": "taxonomy_requirement",
                                "error": "upstream_invalid_response",
                                "details": created,
                            },
                        )
                    executed = request(
                        "POST",
                        "taxonomy_requirement",
                        settings.taxonomy_url,
                        f"/v1/requirements/{requirement_id}/execute",
                        {"expected_revision": revision},
                        timeout_seconds=settings.authoring_timeout_seconds,
                    )
                    current = executed.get("requirement")
                    current = current if isinstance(current, dict) else requirement
                    if executed.get("error") in {"normalization_requirement_pending", "parser_requirement_pending"}:
                        raise RequirementPending({
                            "ok": False,
                            "stage": "taxonomy_requirement",
                            "error": executed["error"],
                            "requirement": current,
                            "upstream": executed.get("upstream"),
                            "normalized": normalized.get("normalized", {}),
                        })
                    if executed.get("ok") is not True or current.get("status") != "succeeded":
                        raise UpstreamError(
                            status.HTTP_422_UNPROCESSABLE_CONTENT,
                            {
                                "ok": False,
                                "stage": "taxonomy_requirement",
                                "error": executed.get("error") or "taxonomy_requirement_failed",
                                "details": executed,
                                "normalized": normalized.get("normalized", {}),
                            },
                        )
                    replayed = process_untracked(input, replay_only=True)
                    replayed["authoring"]["stages"] = [
                        *authoring_stages,
                        {
                            "stage": "taxonomy_requirement",
                            "decision": "semantic_requirement",
                            "requirement_id": requirement_id,
                            "active_release": current.get("taxonomy_release"),
                        },
                        *replayed["authoring"]["stages"],
                    ]
                    return replayed
            if (
                settings.taxonomy_mode in {"mp", "factory"}
                and mapped.get("ok") is not True
                and input.authoring == "auto"
                and not replay_only
                and (
                    has_error(mapped, "taxonomy_mapping_not_found")
                    or has_error(mapped, "taxonomy_mp_artifact_not_found")
                    or has_error(mapped, "factory_mapping_not_found")
                    or has_error(mapped, "factory_active_release_missing")
                )
            ):
                research_payload = {
                    "normalization": normalization_input,
                    "parser_release": parser_release,
                    "normalization_release": normalization_release,
                    "context": normalized.get("context", input.context),
                }
                if settings.taxonomy_mode == "factory":
                    research_payload.update(input.model_dump(mode="json", include=set(_FACTORY_METADATA_FIELDS)))
                researched = request(
                    "POST",
                    "taxonomy_authoring",
                    settings.taxonomy_url,
                    "/v1/research",
                    research_payload,
                    timeout_seconds=settings.authoring_timeout_seconds,
                )
                if researched.get("error") in {"normalization_requirement_pending", "parser_requirement_pending"}:
                    raise RequirementPending({
                        "ok": False,
                        "stage": "taxonomy_authoring",
                        "error": researched["error"],
                        "requirement_id": researched.get("requirement_id"),
                        "requirement": researched.get("requirement"),
                        "upstream": researched.get("upstream"),
                        "normalized": normalized.get("normalized", {}),
                    })
                require_ok("taxonomy_authoring", researched)
                mapped = nested("taxonomy_authoring", researched, "mapping")
                mp_artifact = researched.get("mp_artifact")
                authoring_stages.append(authoring_summary("taxonomy", researched))
                if settings.taxonomy_mode == "factory" and researched.get("requirement_id") is not None:
                    # Taxonomy may close an upstream Normalization requirement during its own research.
                    # Re-read all releases before returning or persisting the original observation.
                    replayed = process_untracked(input, replay_only=True)
                    replayed["authoring"]["stages"] = [
                        *authoring_stages,
                        *replayed["authoring"]["stages"],
                    ]
                    return replayed
            try:
                require_ok("taxonomy", mapped)
            except UpstreamError as error:
                error.detail["normalized"] = normalized.get("normalized", {})
                raise
            if settings.taxonomy_mode == "factory":
                factory_result = nested("taxonomy", mapped, "result")
                factory_identities = nested("taxonomy", factory_result, "releases")
                factory_release = factory_identities.get("factory_release")
                if not isinstance(factory_release, int):
                    raise UpstreamError(
                        status.HTTP_502_BAD_GATEWAY,
                        {"ok": False, "stage": "taxonomy", "error": "upstream_invalid_response", "details": mapped},
                    )
                result["mode"] = "factory"
                result["result"] = factory_result
                result["releases"]["factory"] = factory_release
                if input.persist == "runtime":
                    persisted = request(
                        "POST",
                        "factory_persistence",
                        settings.taxonomy_url,
                        "/v1/factory/persist",
                        {**map_payload, "expected": factory_result},
                    )
                    try:
                        require_ok("factory_persistence", persisted)
                    except UpstreamError as error:
                        error.detail["normalized"] = normalized.get("normalized", {})
                        raise
                    result["persistence"] = persisted
            else:
                taxonomy_release = mapped.get("taxonomy_release")
                if not isinstance(taxonomy_release, int):
                    raise UpstreamError(
                        status.HTTP_502_BAD_GATEWAY,
                        {"ok": False, "stage": "taxonomy", "error": "upstream_invalid_response", "details": mapped},
                    )
                if mapped.get("mp_artifact") is not None:
                    mp_artifact = mapped["mp_artifact"]
                result["event"] = mapped.get("event", {})
                result["taxonomy"] = mapped.get("taxonomy")
                result["unmapped_normalized"] = mapped.get("unmapped_normalized", [])
                result["lineage"]["taxonomy"] = mapped.get("lineage", [])
                result["releases"]["taxonomy"] = taxonomy_release
                if mp_artifact is not None:
                    result["mp_artifact"] = mp_artifact
        if input.include_trace:
            result["stages"] = {
                "parser": parsed,
                "normalization": normalized,
                **({"taxonomy": mapped} if mapped is not None else {}),
            }
        return result

    @app.post("/v1/process", dependencies=[Depends(authorize)], response_model=None)
    def process(input: ProcessRequest) -> dict | JSONResponse:
        runtime_run_id = runs.create_run(input.raw, target=input.target, authoring=input.authoring)
        run_token = _RUNTIME_RUN_ID.set(runtime_run_id)
        stage_token = _CURRENT_STAGE.set("gateway")
        try:
            result = process_untracked(input)
            result["runtime_run_id"] = runtime_run_id
            runs.finish_run(
                runtime_run_id,
                status="succeeded",
                parser_id=result.get("parser_id"),
                result=result,
            )
            return result
        except RequirementPending as pending:
            detail = {**pending.detail, "runtime_run_id": runtime_run_id}
            runs.finish_run(runtime_run_id, status="running", result=detail)
            return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=detail)
        except UpstreamError as error:
            error.detail["runtime_run_id"] = runtime_run_id
            stage = _CURRENT_STAGE.get()
            if stage is not None and stage != "gateway":
                runs.fail_stage(runtime_run_id, stage, error.detail)
            runs.finish_run(runtime_run_id, status="failed", error=error.detail)
            raise
        except Exception as error:
            stage = _CURRENT_STAGE.get()
            detail = {
                "ok": False,
                "stage": stage or "gateway",
                "runtime_run_id": runtime_run_id,
                "error": "runtime_internal_failed",
                "exception_type": type(error).__name__,
            }
            if stage is not None and stage != "gateway":
                runs.fail_stage(runtime_run_id, stage, detail)
            runs.finish_run(runtime_run_id, status="failed", error=detail)
            raise UpstreamError(status.HTTP_502_BAD_GATEWAY, detail) from error
        finally:
            _RUNTIME_RUN_ID.reset(run_token)
            _CURRENT_STAGE.reset(stage_token)

    @app.post("/v1/requirements", dependencies=[Depends(authorize)])
    def create_semantic_requirement(input: dict, http_request: Request) -> dict:
        examples = list(input.get("evidence", []))
        for capability in input.get("capabilities", []):
            if isinstance(capability, dict):
                examples.extend(capability.get("evidence", []))
        raw = next(
            (
                item["raw"]
                for item in examples
                if isinstance(item, dict) and isinstance(item.get("raw"), str)
            ),
            "semantic requirement",
        )
        runtime_run_id = runs.create_run(raw, target="event", authoring="auto")
        token = _RUNTIME_RUN_ID.set(runtime_run_id)
        try:
            body = request(
                "POST",
                "taxonomy_requirement",
                settings.taxonomy_url,
                "/v1/requirements",
                payload=input,
                timeout_seconds=settings.authoring_timeout_seconds,
                correlation_id=runtime_run_id,
                track_stage=False,
            )
            if body.get("ok") is True:
                runs.finish_run(runtime_run_id, status="running", result=body)
            else:
                runs.finish_run(runtime_run_id, status="failed", error=body)
            return {**body, "runtime_run_id": runtime_run_id}
        except UpstreamError as error:
            error.detail["runtime_run_id"] = runtime_run_id
            runs.finish_run(runtime_run_id, status="failed", error=error.detail)
            raise
        finally:
            _RUNTIME_RUN_ID.reset(token)

    @app.get("/v1/requirements", dependencies=[Depends(authorize)])
    def list_semantic_requirements(status: str | None = None, runtime_run_id: str | None = None) -> dict:
        query = httpx.QueryParams({
            key: value
            for key, value in {"status": status, "runtime_run_id": runtime_run_id, "limit": 100}.items()
            if value is not None
        })
        return request(
            "GET",
            "taxonomy_requirement",
            settings.taxonomy_url,
            f"/v1/requirements?{query}",
            correlation_id=runtime_run_id,
            track_stage=False,
        )

    @app.get("/v1/requirements/{requirement_id}", dependencies=[Depends(authorize)])
    def get_semantic_requirement(requirement_id: str, http_request: Request) -> dict:
        runtime_run_id = http_request.headers.get("x-runtime-run-id")
        return request(
            "GET",
            "taxonomy_requirement",
            settings.taxonomy_url,
            f"/v1/requirements/{requirement_id}",
            correlation_id=runtime_run_id,
            track_stage=False,
        )

    @app.post("/v1/requirements/{requirement_id}/execute", dependencies=[Depends(authorize)])
    def execute_semantic_requirement(requirement_id: str, input: dict, http_request: Request) -> dict:
        runtime_run_id = http_request.headers.get("x-runtime-run-id")
        try:
            body = request(
                "POST",
                "taxonomy_requirement",
                settings.taxonomy_url,
                f"/v1/requirements/{requirement_id}/execute",
                payload=input,
                timeout_seconds=settings.authoring_timeout_seconds,
                correlation_id=runtime_run_id,
                track_stage=False,
            )
        except UpstreamError as error:
            if runtime_run_id and runs.get_run(runtime_run_id) is not None:
                runs.finish_run(runtime_run_id, status="failed", error=error.detail)
            raise
        if runtime_run_id and runs.get_run(runtime_run_id) is not None:
            requirement_body = body.get("requirement")
            requirement = requirement_body if isinstance(requirement_body, dict) else {}
            if body.get("ok") is True and requirement.get("status") == "succeeded":
                run_status = "succeeded"
            elif body.get("error") in {"normalization_requirement_pending", "parser_requirement_pending"}:
                run_status = "running"
            else:
                run_status = "failed"
            runs.finish_run(
                runtime_run_id,
                status=run_status,
                result=body if run_status != "failed" else None,
                error=None if run_status != "failed" else body,
            )
        return body

    @app.get("/v1/mp-artifacts", dependencies=[Depends(authorize), Depends(require_mp_taxonomy)])
    def list_mp_artifacts(runtime_run_id: str | None = None, parser_id: str | None = None) -> dict:
        query = httpx.QueryParams({
            key: value
            for key, value in {"runtime_run_id": runtime_run_id, "parser_id": parser_id, "limit": 100}.items()
            if value is not None
        })
        return request(
            "GET",
            "taxonomy_artifact",
            settings.taxonomy_url,
            f"/v1/mp-artifacts?{query}",
            track_stage=False,
        )

    @app.get("/v1/mp-artifacts/{artifact_id}", dependencies=[Depends(authorize), Depends(require_mp_taxonomy)])
    def get_mp_artifact(artifact_id: str) -> dict:
        return request(
            "GET",
            "taxonomy_artifact",
            settings.taxonomy_url,
            f"/v1/mp-artifacts/{artifact_id}",
            track_stage=False,
        )

    @app.get("/v1/mp-artifacts/{artifact_id}/formula.xp", dependencies=[Depends(authorize), Depends(require_mp_taxonomy)])
    def download_mp_formula(artifact_id: str) -> Response:
        return download("taxonomy_artifact", settings.taxonomy_url, f"/v1/mp-artifacts/{artifact_id}/formula.xp")

    @app.get("/v1/mp-artifacts/{artifact_id}/formulas_graph.json", dependencies=[Depends(authorize), Depends(require_mp_taxonomy)])
    def download_mp_graph(artifact_id: str) -> Response:
        return download(
            "taxonomy_artifact",
            settings.taxonomy_url,
            f"/v1/mp-artifacts/{artifact_id}/formulas_graph.json",
        )

    @app.get("/v1/mp-artifacts/{artifact_id}/validation.json", dependencies=[Depends(authorize), Depends(require_mp_taxonomy)])
    def download_mp_validation(artifact_id: str) -> Response:
        return download("taxonomy_artifact", settings.taxonomy_url, f"/v1/mp-artifacts/{artifact_id}/validation.json")

    @app.get("/v1/mp-artifacts/{artifact_id}/package.zip", dependencies=[Depends(authorize), Depends(require_mp_taxonomy)])
    def download_mp_package(artifact_id: str) -> Response:
        return download("taxonomy_artifact", settings.taxonomy_url, f"/v1/mp-artifacts/{artifact_id}/package.zip")

    @app.post("/v1/factory/modules/search", dependencies=[Depends(authorize), Depends(require_factory_taxonomy)])
    def search_factory_module(input: dict) -> dict:
        return request(
            "POST",
            "factory_projection",
            settings.taxonomy_url,
            "/v1/factory/modules/search",
            payload=input,
            track_stage=False,
        )

    @app.post("/v1/factory/events/search", dependencies=[Depends(authorize), Depends(require_factory_taxonomy)])
    def search_factory_events(input: dict) -> dict:
        return request(
            "POST",
            "factory_event",
            settings.taxonomy_url,
            "/v1/factory/events/search",
            payload=input,
            track_stage=False,
        )

    @app.get("/v1/runs", dependencies=[Depends(authorize)])
    def list_runtime_runs(status: str | None = None, limit: int = 50) -> dict:
        bounded_limit = max(1, min(limit, 100))
        return {"ok": True, "items": runs.list_runs(status=status, limit=bounded_limit)}

    @app.get("/v1/runs/{runtime_run_id}", dependencies=[Depends(authorize)])
    def get_runtime_run(runtime_run_id: str) -> dict:
        record = runs.get_run(runtime_run_id)
        if record is None:
            raise UpstreamError(
                status.HTTP_404_NOT_FOUND,
                {"ok": False, "stage": "gateway", "error": "runtime_run_not_found"},
            )
        return {"ok": True, "run": record}

    @app.get("/v1/runs/{runtime_run_id}/evidence", dependencies=[Depends(authorize)])
    def get_runtime_evidence(runtime_run_id: str) -> dict:
        if runs.get_run(runtime_run_id) is None:
            raise UpstreamError(
                status.HTTP_404_NOT_FOUND,
                {"ok": False, "stage": "gateway", "error": "runtime_run_not_found"},
            )
        evidence = {}
        for agent, base_url in (
            ("parser", settings.parser_url),
            ("normalization", settings.normalization_url),
            ("taxonomy", settings.taxonomy_url),
        ):
            stage = f"{agent}_evidence"
            traces = request(
                "GET",
                stage,
                base_url,
                f"/v1/traces?runtime_run_id={runtime_run_id}&limit=100",
                correlation_id=runtime_run_id,
                track_stage=False,
            )
            feedback = request(
                "GET",
                stage,
                base_url,
                "/v1/feedback?status=open",
                correlation_id=runtime_run_id,
                track_stage=False,
            )
            analysis = request(
                "GET",
                stage,
                base_url,
                f"/v1/analysis/runs?runtime_run_id={runtime_run_id}&limit=100",
                correlation_id=runtime_run_id,
                track_stage=False,
            )
            evidence[agent] = {
                "traces": traces.get("items", []),
                "open_feedback": feedback.get("items", []),
                "analysis_runs": analysis.get("items", []),
            }
        return {"ok": True, "runtime_run_id": runtime_run_id, "evidence": evidence}

    @app.get("/v1/config", dependencies=[Depends(authorize)])
    def runtime_config() -> dict:
        return {"ok": True, "settings": settings.public_dict()}

    return app


def main() -> None:
    settings = Settings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
