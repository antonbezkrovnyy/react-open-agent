"""Synchronous deterministic Taxonomy HTTP runtime over active mappings."""

from collections.abc import Callable
from contextlib import asynccontextmanager
import hmac
from pathlib import Path
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request as HttpRequest, status
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
import uvicorn

from normalization_agent.domain.models.registry import NormalizationResult
from agent_core.trajectory import TrajectoryRecorder
from taxonomy_agent import agent as taxonomy_agent
from taxonomy_agent.config import ApiSettings
from taxonomy_agent.domain.models.mp_artifact import MpXpArtifact
from taxonomy_agent.services.runtime import TaxonomyService
from taxonomy_agent.services import analysis as analysis_service
from taxonomy_agent.services import mp_artifacts as mp_artifact_service
from taxonomy_agent.services import traces as trace_service


class MapRequest(BaseModel):
    """A complete NormalizationResult plus the releases that produced it."""

    model_config = ConfigDict(extra="forbid")

    normalization: NormalizationResult = Field(description="Complete typed result returned by the normalization API")
    parser_release: int = Field(ge=0, description="Parser release that produced the captures")
    normalization_release: int = Field(ge=0, description="Normalization release that produced the normalized fields")


class ResearchMapRequest(MapRequest):
    """A normalized observation explicitly submitted for taxonomy authoring."""

    context: dict = Field(default_factory=dict, description="Observation context for the taxonomy investigation")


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
    def map_normalized(request: MapRequest, http_request: HttpRequest) -> dict:
        service = runtime_service()
        result = service.map_normalized(
            request.normalization,
            parser_release=request.parser_release,
            normalization_release=request.normalization_release,
        )
        taxonomy_release = service.load_active().version
        mp_artifact = None
        if result.ok and settings.target_mode == "mp":
            mp_artifact = next(
                (
                    item
                    for item in mp_artifact_service.list_mp_artifacts(
                        parser_id=request.normalization.parser_id,
                        limit=100,
                    )
                    if item["taxonomy_release"] == taxonomy_release
                ),
                None,
            )
        payload = result.model_dump(mode="json")
        if result.ok and settings.target_mode == "mp" and mp_artifact is None:
            payload.update({
                "ok": False,
                "event": {},
                "lineage": [],
                "errors": ["taxonomy_mp_artifact_not_found"],
            })
        return _with_run_id({
            **payload,
            "taxonomy": service.taxonomy,
            "taxonomy_release": taxonomy_release,
            **({"mp_artifact": mp_artifact} if mp_artifact is not None else {}),
        }, http_request)

    @app.post("/v1/research", dependencies=[Depends(authorize)])
    def research(request: ResearchMapRequest, http_request: HttpRequest) -> dict:
        service = runtime_service()
        stale_mappings = [
            item.parser_id
            for item in getattr(service.load_active(), "mappings", [])
            if item.normalization_release != request.normalization_release
        ]
        if stale_mappings:
            maintenance = service.refresh_normalization_release()
            if not maintenance.get("ok"):
                return {
                    "ok": False,
                    "error": "taxonomy_maintenance_failed",
                    "stale_mappings": stale_mappings,
                    "maintenance": maintenance,
                }
            service = runtime_service()
        runner = research_runner or taxonomy_agent.suggest
        normalized = request.normalization
        context = request.context or normalized.context.model_dump(mode="json")
        trace_path = Path(settings.trace_dir) / f"{uuid4().hex}.jsonl"
        trajectory = None
        case = {}

        def persist_trace(status: str, research_id: object, taxonomy_release: int) -> None:
            if trajectory is None:
                return
            trace_service.save_from_file(
                trace_id=trajectory.trace_id,
                path=trace_path,
                runtime_run_id=_runtime_run_id(http_request),
                case_id=case.get("case_id"),
                research_id=None if research_id is None else str(research_id),
                parser_id=normalized.parser_id,
                status=status,
                parser_release=request.parser_release,
                normalization_release=request.normalization_release,
                taxonomy_release=taxonomy_release,
                retention=settings.trace_retention,
            )

        try:
            with TrajectoryRecorder(trace_path, {
                "source": "taxonomy_api",
                "parser_id": normalized.parser_id,
                "runtime_run_id": _runtime_run_id(http_request),
            }) as trajectory:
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
                    target_mode=settings.target_mode,
                    runtime_run_id=_runtime_run_id(http_request),
                )
        except Exception as error:
            persist_trace("failed", None, service.load_active().version)
            return {
                "ok": False,
                "error": "taxonomy_authoring_failed",
                "exception_type": type(error).__name__,
                "trace_id": None if trajectory is None else trajectory.trace_id,
            }
        case = result.get("case") or {}
        if not result.get("ok"):
            persist_trace("failed", result.get("research_id"), service.load_active().version)
            return {
                "ok": False,
                "error": result.get("error") or "taxonomy_authoring_failed",
                "case_id": case.get("case_id"),
                "research_id": result.get("research_id"),
                "trace_id": trajectory.trace_id,
                "research": result,
            }
        mapped = service.map_normalized(
            normalized,
            parser_release=request.parser_release,
            normalization_release=request.normalization_release,
        )
        taxonomy_release = service.load_active().version
        mp_artifact = result.get("mp_artifact")
        stored_artifact = None
        if mapped.ok and settings.target_mode == "mp":
            artifact_id = mp_artifact.get("artifact_id") if isinstance(mp_artifact, dict) else None
            stored = mp_artifact_service.get_mp_artifact(artifact_id) if isinstance(artifact_id, str) else None
            stored_artifact = stored.public_dict() if stored is not None else None
            if stored_artifact != mp_artifact:
                persist_trace("failed", result.get("research_id"), taxonomy_release)
                return {
                    "ok": False,
                    "error": "taxonomy_mp_artifact_mismatch",
                    "case_id": case.get("case_id"),
                    "research_id": result.get("research_id"),
                    "trace_id": trajectory.trace_id,
                }
        persist_trace(
            "succeeded" if mapped.ok else "failed",
            result.get("research_id"),
            taxonomy_release,
        )
        if not mapped.ok:
            return {
                "ok": False,
                "error": "taxonomy_authoring_replay_failed",
                "case_id": case.get("case_id"),
                "research_id": result.get("research_id"),
                "trace_id": trajectory.trace_id,
                "mapping": mapped.model_dump(mode="json"),
            }
        return _with_run_id({
            "ok": True,
            "case_id": case.get("case_id"),
            "research_id": result.get("research_id"),
            "trace_id": trajectory.trace_id,
            "decision": (result.get("response") or {}).get("decision"),
            "draft": result.get("draft"),
            "publish": result.get("publish"),
            "mapping": {
                **mapped.model_dump(mode="json"),
                "taxonomy": service.taxonomy,
                "taxonomy_release": taxonomy_release,
            },
            "active_release": taxonomy_release,
            **({"mp_artifact": stored_artifact} if stored_artifact is not None else {}),
            "open_feedback": service.feedback("open")["total"],
        }, http_request)

    def required_artifact(artifact_id: str) -> MpXpArtifact:
        artifact = mp_artifact_service.get_mp_artifact(artifact_id)
        if artifact is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "taxonomy_mp_artifact_not_found", "artifact_id": artifact_id},
            )
        return artifact

    @app.get("/v1/mp-artifacts", dependencies=[Depends(authorize)])
    def list_artifacts(runtime_run_id: str | None = None, parser_id: str | None = None, limit: int = 50) -> dict:
        items = mp_artifact_service.list_mp_artifacts(
            runtime_run_id=runtime_run_id,
            parser_id=parser_id,
            limit=max(1, min(limit, 100)),
        )
        return {"ok": True, "items": items, "total": len(items)}

    @app.get("/v1/mp-artifacts/{artifact_id}", dependencies=[Depends(authorize)])
    def get_artifact(artifact_id: str) -> dict:
        artifact = required_artifact(artifact_id)
        return {
            "ok": True,
            "artifact": artifact.public_dict(),
            "downloads": {
                "package": f"/v1/mp-artifacts/{artifact_id}/package.zip",
                "formula": f"/v1/mp-artifacts/{artifact_id}/formula.xp",
                "graph": f"/v1/mp-artifacts/{artifact_id}/formulas_graph.json",
                "validation": f"/v1/mp-artifacts/{artifact_id}/validation.json",
            },
        }

    @app.get("/v1/mp-artifacts/{artifact_id}/formula.xp", dependencies=[Depends(authorize)])
    def download_formula(artifact_id: str) -> Response:
        artifact = required_artifact(artifact_id)
        return Response(
            content=artifact.formula,
            media_type="text/plain; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="formula.xp"',
                "X-Artifact-Sha256": artifact.formula_sha256,
            },
        )

    @app.get("/v1/mp-artifacts/{artifact_id}/formulas_graph.json", dependencies=[Depends(authorize)])
    def download_graph(artifact_id: str) -> Response:
        artifact = required_artifact(artifact_id)
        return Response(
            content=artifact.graph,
            media_type="application/json",
            headers={
                "Content-Disposition": 'attachment; filename="formulas_graph.json"',
                "X-Artifact-Sha256": artifact.graph_sha256,
            },
        )

    @app.get("/v1/mp-artifacts/{artifact_id}/validation.json", dependencies=[Depends(authorize)])
    def download_validation(artifact_id: str) -> JSONResponse:
        artifact = required_artifact(artifact_id)
        return JSONResponse(
            content=artifact.validation,
            headers={"Content-Disposition": 'attachment; filename="validation.json"'},
        )

    @app.get("/v1/mp-artifacts/{artifact_id}/package.zip", dependencies=[Depends(authorize)])
    def download_package(artifact_id: str) -> Response:
        artifact = required_artifact(artifact_id)
        return Response(
            content=mp_artifact_service.artifact_package(artifact),
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="mp-xp-{artifact_id[:12]}.zip"'},
        )

    @app.post("/v1/analysis/run", dependencies=[Depends(authorize)])
    def run_analysis(http_request: HttpRequest, force: bool = False) -> dict:
        return analysis_service.maybe_run(
            force=force,
            runtime_run_id=_runtime_run_id(http_request),
            taxonomy=settings.taxonomy,
            taxonomy_service=runtime_service(),
        )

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
                detail={"error": "taxonomy_analysis_run_not_found", "analysis_id": analysis_id},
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
                detail={"error": "taxonomy_trace_not_found", "trace_id": trace_id},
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
