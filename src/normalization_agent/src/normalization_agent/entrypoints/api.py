"""Synchronous deterministic Normalization HTTP runtime over active releases."""

from collections.abc import Callable
from contextlib import asynccontextmanager
import hmac
from pathlib import Path
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
import uvicorn

from normalization_agent import agent as normalization_agent
from normalization_agent.config import ApiSettings
from normalization_agent.domain.models.registry import NormalizationContext, NormalizationResult
from normalization_agent.services.runtime import NormalizationService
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
    def normalize(request: NormalizeRequest) -> dict:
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
            return {
                **result,
                "parser_release": parser_release,
                "normalization_release": normalization_release,
            }
        result = service.normalize(
            request.parser_id,
            request.raw,
            request.context,
            captures=request.captures,
            trace=request.trace,
        )
        return {
            **result,
            "parser_release": parser_release,
            "normalization_release": normalization_release,
        }

    @app.post("/v1/research", dependencies=[Depends(authorize)])
    def research(request: ResearchRequest) -> dict:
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
        try:
            case = service.start_case(request.parser_id, request.raw, request.context)
            result = runner(
                "Research this parsed observation, create or extend its normalization profile using the existing "
                "registry contracts, submit the case, and let the controller validate and publish the exact candidate. "
                "Do not change parser definitions.",
                request.raw,
                request.parser_id,
                normalization_work(service.snapshot, request.parser_id),
                parser_snapshot=service.parser_snapshot,
                normalization_snapshot=service.snapshot,
                context=request.context,
                allow_save=True,
                allow_publish=True,
                case_id=case["case_id"],
                trajectory_path=Path(settings.trace_dir) / f"{uuid4().hex}.jsonl",
                trace_context={"source": "normalization_api", "case_id": case["case_id"]},
                target_mode="native",
            )
        except Exception as error:
            return {
                "ok": False,
                "error": "normalization_authoring_failed",
                "exception_type": type(error).__name__,
                "case_id": None if case is None else case["case_id"],
            }
        case_id = case["case_id"]
        if not result.get("ok"):
            return {
                "ok": False,
                "error": result.get("error") or "normalization_authoring_failed",
                "case_id": case_id,
                "research_id": result.get("research_id"),
                "research": result,
            }
        fresh = NormalizationService() if normalization_service is None else runtime_service()
        normalized = fresh.normalize(request.parser_id, request.raw, request.context)
        normalization_release = fresh.snapshot.version
        if not normalized.get("ok"):
            return {
                "ok": False,
                "error": "normalization_authoring_replay_failed",
                "case_id": case_id,
                "research_id": result.get("research_id"),
                "normalization": normalized,
            }
        return {
            "ok": True,
            "case_id": case_id,
            "research_id": result.get("research_id"),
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
        }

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
