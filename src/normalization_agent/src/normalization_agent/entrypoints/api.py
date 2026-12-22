"""Synchronous deterministic Normalization HTTP runtime over active releases."""

from collections.abc import Callable
from contextlib import asynccontextmanager
import hmac
from pathlib import Path
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request as HttpRequest, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
import uvicorn

from agent_core.trajectory import TrajectoryRecorder
from normalization_agent import agent as normalization_agent
from normalization_agent.agent import dream as dream_agent
from normalization_agent.config import ApiSettings
from normalization_agent.domain.models.registry import NormalizationContext, NormalizationResult
from normalization_agent.services.runtime import NormalizationService
from normalization_agent.services import analysis as analysis_service
from normalization_agent.services import traces as trace_service
from normalization_agent.services.workbench import normalization_work


class NormalizeRequest(BaseModel):
    """Parser output and observation context accepted by the normalization runtime."""

    model_config = ConfigDict(extra="forbid")

    raw: str = Field(min_length=1, description="Exact RAW processed by the parser")
    parser_id: str = Field(min_length=1, description="Parser selected by global dispatch or by the caller")
    context: dict = Field(default_factory=dict, description="Timezone, reference time and rollover context")
    parser_release: int | None = Field(default=None, ge=0, description="Parser release returned by /v1/parse")
    captures: dict | None = Field(default=None, description="Optional parser captures to verify against a fresh execution")
    trace: list[dict] | None = Field(default=None, description="Optional parser trace to verify against a fresh execution")


class ResearchRequest(BaseModel):
    """One parsed observation explicitly submitted for normalization authoring."""

    model_config = ConfigDict(extra="forbid")

    raw: str = Field(min_length=1, description="Exact RAW proven by the parser")
    parser_id: str = Field(min_length=1, description="Parser selected for this observation")
    context: dict = Field(default_factory=dict, description="Observation context preserved through authoring and replay")
    parser_release: int = Field(ge=0, description="Parser release that proved the captures")


def _runtime_run_id(request: HttpRequest | None) -> str | None:
    if request is None:
        return None
    value = request.headers.get("x-runtime-run-id", "")
    return value if len(value) == 32 and all(char in "0123456789abcdef" for char in value) else None


def _with_run_id(payload: dict, request: HttpRequest) -> dict:
    runtime_run_id = _runtime_run_id(request)
    return {**payload, **({"runtime_run_id": runtime_run_id} if runtime_run_id is not None else {})}


def create_app(
    settings: ApiSettings | None = None,
    *,
    normalization_service: NormalizationService | None = None,
    research_runner: Callable | None = None,
) -> FastAPI:
    settings = settings or ApiSettings()
    bearer = HTTPBearer(auto_error=False)

    def runtime_service() -> NormalizationService:
        # Releases can be published by a separate authoring process after this API starts.
        return normalization_service or NormalizationService()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        runtime_service().status()
        yield

    app = FastAPI(
        title="Normalization Agent Runtime API",
        version="1.0.0",
        lifespan=lifespan,
        description="Deterministic active-release normalization; no LLM calls are made by this API.",
    )

    @app.middleware("http")
    async def propagate_runtime_run_id(request: HttpRequest, call_next):
        response = await call_next(request)
        runtime_run_id = _runtime_run_id(request)
        if runtime_run_id is not None:
            response.headers["X-Runtime-Run-Id"] = runtime_run_id
        return response

    def authorize(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> None:
        expected = settings.bearer_token
        if expected and (
            credentials is None
            or credentials.scheme.lower() != "bearer"
            or not hmac.compare_digest(credentials.credentials, expected)
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error": "api_unauthorized"},
                headers={"WWW-Authenticate": "Bearer"},
            )

    @app.get("/health/live")
    def live() -> dict:
        return {"ok": True, "service": "normalization-agent"}

    @app.get("/health/ready")
    def ready() -> dict:
        try:
            report = runtime_service().status()
        except Exception as error:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"error": "database_not_ready", "exception_type": type(error).__name__},
            ) from error
        return {**report, "service": "normalization-agent"}

    @app.post("/v1/normalize", dependencies=[Depends(authorize)])
    def normalize(request: NormalizeRequest, http_request: HttpRequest) -> dict:
        service = runtime_service()
        parser_release = service.parser_snapshot.version
        normalization_release = service.snapshot.version
        if request.parser_release is not None and request.parser_release != parser_release:
            result = NormalizationResult(
                ok=False,
                parser_id=request.parser_id,
                raw=request.raw,
                context=NormalizationContext.model_validate(request.context),
                captures=request.captures or {},
                normalized={},
                lineage=[],
                unused_captures=request.captures or {},
                errors=[f"parser_release_mismatch:expected={parser_release}:actual={request.parser_release}"],
                parser_trace=request.trace or [],
            ).model_dump(mode="json")
            return _with_run_id({
                **result,
                "parser_release": parser_release,
                "normalization_release": normalization_release,
            }, http_request)
        result = service.normalize(
            request.parser_id,
            request.raw,
            request.context,
            captures=request.captures,
            trace=request.trace,
        )
        return _with_run_id({
            **result,
            "parser_release": parser_release,
            "normalization_release": normalization_release,
        }, http_request)

    @app.post("/v1/research", dependencies=[Depends(authorize)])
    def research(request: ResearchRequest, http_request: HttpRequest) -> dict:
        service = runtime_service()
        parser_release = service.parser_snapshot.version
        if request.parser_release != parser_release:
            return {
                "ok": False,
                "error": "parser_release_mismatch",
                "errors": [f"parser_release_mismatch:expected={parser_release}:actual={request.parser_release}"],
                "parser_release": parser_release,
            }
        stale_profiles = [
            profile.parser_id
            for profile in getattr(service.snapshot, "normalization_profiles", [])
            if profile.parser_release != parser_release
        ]
        if stale_profiles:
            maintenance = service.dream(apply=True, force=True, runner=dream_agent.run_dream)
            if not maintenance.get("application", {}).get("ok"):
                return {
                    "ok": False,
                    "error": "normalization_maintenance_failed",
                    "stale_profiles": stale_profiles,
                    "maintenance": maintenance,
                }
            service = runtime_service()
            parser_release = service.parser_snapshot.version
            if request.parser_release != parser_release:
                return {
                    "ok": False,
                    "error": "parser_release_mismatch",
                    "errors": [f"parser_release_mismatch:expected={parser_release}:actual={request.parser_release}"],
                    "parser_release": parser_release,
                }
        runner = research_runner or normalization_agent.suggest
        case = None
        trace_path = Path(settings.trace_dir) / f"{uuid4().hex}.jsonl"
        trajectory = None

        def persist_trace(status: str, research_id: object, normalization_release: int) -> None:
            if trajectory is None:
                return
            trace_service.save_from_file(
                trace_id=trajectory.trace_id,
                path=trace_path,
                runtime_run_id=_runtime_run_id(http_request),
                case_id=None if case is None else case["case_id"],
                research_id=None if research_id is None else str(research_id),
                parser_id=request.parser_id,
                status=status,
                parser_release=parser_release,
                normalization_release=normalization_release,
                retention=settings.trace_retention,
            )

        try:
            with TrajectoryRecorder(trace_path, {
                "source": "normalization_api",
                "runtime_run_id": _runtime_run_id(http_request),
            }) as trajectory:
                case = service.start_case(request.parser_id, request.raw, request.context)
                result = runner(
                    "Research this parsed observation, create or extend its normalization profile using the existing "
                    "registry contracts, submit the case, and let the controller validate and publish the exact "
                    "candidate. Do not change parser definitions.",
                    request.raw,
                    request.parser_id,
                    normalization_work(service.snapshot, request.parser_id),
                    parser_snapshot=service.parser_snapshot,
                    normalization_snapshot=service.snapshot,
                    context=request.context,
                    allow_save=True,
                    allow_publish=True,
                    case_id=case["case_id"],
                    trajectory=trajectory,
                    target_mode=settings.mode,
                )
        except Exception as error:
            persist_trace("failed", None, service.snapshot.version)
            return {
                "ok": False,
                "error": "normalization_authoring_failed",
                "exception_type": type(error).__name__,
                "case_id": None if case is None else case["case_id"],
            }
        case_id = case["case_id"]
        if not result.get("ok"):
            persist_trace("failed", result.get("research_id"), service.snapshot.version)
            return {
                "ok": False,
                "error": result.get("error") or "normalization_authoring_failed",
                "case_id": case_id,
                "research_id": result.get("research_id"),
                "trace_id": trajectory.trace_id,
                "research": result,
            }
        fresh = NormalizationService() if normalization_service is None else runtime_service()
        normalized = fresh.normalize(request.parser_id, request.raw, request.context)
        normalization_release = fresh.snapshot.version
        persist_trace(
            "succeeded" if normalized.get("ok") else "failed",
            result.get("research_id"),
            normalization_release,
        )
        if not normalized.get("ok"):
            return {
                "ok": False,
                "error": "normalization_authoring_replay_failed",
                "case_id": case_id,
                "research_id": result.get("research_id"),
                "trace_id": trajectory.trace_id,
                "normalization": normalized,
            }
        return _with_run_id({
            "ok": True,
            "case_id": case_id,
            "research_id": result.get("research_id"),
            "trace_id": trajectory.trace_id,
            "decision": (result.get("response") or {}).get("decision"),
            "draft": result.get("draft"),
            "publish": result.get("publish"),
            "normalization": {
                **normalized,
                "parser_release": parser_release,
                "normalization_release": normalization_release,
            },
            "active_release": normalization_release,
            "open_feedback": fresh.feedback("open")["total"],
        }, http_request)

    @app.post("/v1/analysis/run", dependencies=[Depends(authorize)])
    def run_analysis(http_request: HttpRequest, force: bool = False) -> dict:
        return analysis_service.maybe_run(force=force, runtime_run_id=_runtime_run_id(http_request))

    @app.get("/v1/analysis/runs", dependencies=[Depends(authorize)])
    def analysis_runs(status: str | None = None, runtime_run_id: str | None = None, limit: int = 50) -> dict:
        items = analysis_service.list_analysis_runs(
            status=status,
            runtime_run_id=runtime_run_id,
            limit=max(1, min(limit, 100)),
        )
        return {"ok": True, "items": items, "total": len(items)}

    @app.get("/v1/analysis/runs/{analysis_id}", dependencies=[Depends(authorize)])
    def analysis_run(analysis_id: str) -> dict:
        item = analysis_service.get_analysis_run(analysis_id)
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "normalization_analysis_run_not_found", "analysis_id": analysis_id},
            )
        return {"ok": True, "analysis": item}

    @app.get("/v1/analysis/findings", dependencies=[Depends(authorize)])
    def analysis_findings(analysis_id: str = "", limit: int = 100) -> dict:
        items = analysis_service.list_analysis_findings(analysis_id=analysis_id, limit=max(1, min(limit, 500)))
        return {"ok": True, "items": items, "total": len(items)}

    @app.get("/v1/traces", dependencies=[Depends(authorize)])
    def list_traces(status: str | None = None, runtime_run_id: str | None = None, limit: int = 50) -> dict:
        items = trace_service.list_traces(
            status=status,
            runtime_run_id=runtime_run_id,
            limit=max(1, min(limit, 100)),
        )
        return {"ok": True, "items": items, "total": len(items)}

    @app.get("/v1/traces/{trace_id}", dependencies=[Depends(authorize)])
    def get_trace(trace_id: str) -> dict:
        item = trace_service.get(trace_id)
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "normalization_trace_not_found", "trace_id": trace_id},
            )
        return {"ok": True, "trace": item}

    @app.get("/v1/feedback", dependencies=[Depends(authorize)])
    def feedback(status: str = "open") -> dict:
        return runtime_service().feedback(status)

    @app.get("/v1/registry/summary", dependencies=[Depends(authorize)])
    def registry_summary() -> dict:
        return runtime_service().status()

    @app.get("/v1/config", dependencies=[Depends(authorize)])
    def runtime_config() -> dict:
        return {"ok": True, "settings": settings.public_dict()}

    return app


def main() -> None:
    settings = ApiSettings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
