"""Synchronous deterministic Taxonomy HTTP runtime over active mappings."""

from collections.abc import Callable
from contextlib import asynccontextmanager
import hmac
from pathlib import Path
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
import uvicorn

from normalization_agent.domain.models.registry import NormalizationResult
from agent_core.trajectory import TrajectoryRecorder
from taxonomy_agent import agent as taxonomy_agent
from taxonomy_agent.config import ApiSettings
from taxonomy_agent.services.runtime import TaxonomyService


class MapRequest(BaseModel):
    """A complete NormalizationResult plus the releases that produced it."""

    model_config = ConfigDict(extra="forbid")

    normalization: NormalizationResult = Field(description="Complete typed result returned by the normalization API")
    parser_release: int = Field(ge=0, description="Parser release that produced the captures")
    normalization_release: int = Field(ge=0, description="Normalization release that produced the normalized fields")


class ResearchMapRequest(MapRequest):
    """A normalized observation explicitly submitted for taxonomy authoring."""

    context: dict = Field(default_factory=dict, description="Observation context for the taxonomy investigation")


def create_app(
    settings: ApiSettings | None = None,
    *,
    taxonomy_service: TaxonomyService | None = None,
    research_runner: Callable | None = None,
) -> FastAPI:
    settings = settings or ApiSettings()
    bearer = HTTPBearer(auto_error=False)

    def runtime_service() -> TaxonomyService:
        # Upstream parser/normalization releases may change while this process stays alive.
        return taxonomy_service or TaxonomyService(taxonomy=settings.taxonomy)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        runtime_service().status()
        yield

    app = FastAPI(
        title="Taxonomy Agent Runtime API",
        version="1.0.0",
        lifespan=lifespan,
        description="Deterministic mapping of an existing NormalizationResult; no LLM calls are made by this API.",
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
        selected = taxonomy_service.taxonomy if taxonomy_service is not None else settings.taxonomy
        return {"ok": True, "service": "taxonomy-agent", "taxonomy": selected}

    @app.get("/health/ready")
    def ready() -> dict:
        try:
            report = runtime_service().status()
        except Exception as error:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"error": "database_not_ready", "exception_type": type(error).__name__},
            ) from error
        return {**report, "service": "taxonomy-agent"}

    @app.post("/v1/map", dependencies=[Depends(authorize)])
    def map_normalized(request: MapRequest) -> dict:
        service = runtime_service()
        result = service.map_normalized(
            request.normalization,
            parser_release=request.parser_release,
            normalization_release=request.normalization_release,
        )
        return {
            **result.model_dump(mode="json"),
            "taxonomy": service.taxonomy,
            "taxonomy_release": service.load_active().version,
        }

    @app.post("/v1/research", dependencies=[Depends(authorize)])
    def research(request: ResearchMapRequest) -> dict:
        service = runtime_service()
        runner = research_runner or taxonomy_agent.suggest
        normalized = request.normalization
        context = request.context or normalized.context.model_dump(mode="json")
        try:
            with TrajectoryRecorder(
                Path(settings.trace_dir) / f"{uuid4().hex}.jsonl",
                {"source": "taxonomy_api", "parser_id": normalized.parser_id},
            ) as trajectory:
                result = runner(
                    service,
                    normalized.parser_id,
                    normalized.raw,
                    task=(
                        "Research this normalized observation, create or extend its taxonomy mapping using the "
                        "complete active reference, submit the case, and let the controller validate and publish "
                        "the exact candidate. Do not change parser or normalization definitions."
                    ),
                    context=context,
                    create_case=True,
                    allow_save=True,
                    allow_publish=True,
                    trajectory=trajectory,
                    target_mode="native",
                )
        except Exception as error:
            return {
                "ok": False,
                "error": "taxonomy_authoring_failed",
                "exception_type": type(error).__name__,
            }
        case = result.get("case") or {}
        if not result.get("ok"):
            return {
                "ok": False,
                "error": result.get("error") or "taxonomy_authoring_failed",
                "case_id": case.get("case_id"),
                "research_id": result.get("research_id"),
                "research": result,
            }
        mapped = service.map_normalized(
            normalized,
            parser_release=request.parser_release,
            normalization_release=request.normalization_release,
        )
        if not mapped.ok:
            return {
                "ok": False,
                "error": "taxonomy_authoring_replay_failed",
                "case_id": case.get("case_id"),
                "research_id": result.get("research_id"),
                "mapping": mapped.model_dump(mode="json"),
            }
        return {
            "ok": True,
            "case_id": case.get("case_id"),
            "research_id": result.get("research_id"),
            "decision": (result.get("response") or {}).get("decision"),
            "draft": result.get("draft"),
            "publish": result.get("publish"),
            "mapping": {
                **mapped.model_dump(mode="json"),
                "taxonomy": service.taxonomy,
                "taxonomy_release": service.load_active().version,
            },
            "active_release": service.load_active().version,
            "open_feedback": service.feedback("open")["total"],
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
