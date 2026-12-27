"""Synchronous deterministic Taxonomy HTTP runtime over active mappings."""

from collections.abc import Callable
from contextlib import asynccontextmanager
import hmac
import json
from pathlib import Path
from typing import cast
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException, Request as HttpRequest, status
from fastapi.responses import JSONResponse, Response
import httpx
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from typing import Literal
import uvicorn

from normalization_agent.domain.models.registry import NormalizationContext, NormalizationResult
from normalization_agent.domain.models.transformations import SemanticCapability, SemanticExample, TransformationContract
from taxonomy_agent.services.durable_traces import durable_trajectory as TrajectoryRecorder
from taxonomy_agent.config import Settings, validate_api_mode
from taxonomy_agent.domain.models.factory import FactoryRecordMetadata, FactoryResult, NonBlank
from taxonomy_agent.domain.mp.artifact import MpXpArtifact
from taxonomy_agent.domain.models.requirements import SemanticRequirement
from taxonomy_agent.services import requirements as requirement_service
from taxonomy_agent.services.factory import RuntimeNativeTaxonomy
from taxonomy_agent.services.factory_core import ClickHouseFactoryCore
from taxonomy_agent.services.factory_event import FactoryEventService
from taxonomy_agent.services.factory_persistence import FactoryPersistenceService
from taxonomy_agent.services.factory_archive import FactoryArchiveStore
from taxonomy_agent.services.factory_iceberg_search import ClickHouseIcebergProjectionReader
from taxonomy_agent.services.factory_iceberg_store import FactoryIcebergConfig, FactoryIcebergProjectionStore
from taxonomy_agent.services.factory_materialization import FactoryMaterializationService
from taxonomy_agent.services.factory_projection_search import (
    ClickHouseProjectionReader,
    FactoryModuleSearchService,
)
from taxonomy_agent.services.factory_projection_store import FactoryProjectionStore
from taxonomy_agent.services.authoring import AuthoringMpTaxonomy, AuthoringNativeTaxonomy
from taxonomy_agent.services import factory_requirements as factory_requirement_service
from taxonomy_agent.services.research import list_feedback
from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy
from taxonomy_agent.services.mp.normalization import MpNormalizationError, build_mp_taxonomy_service
from taxonomy_agent.services import analysis as analysis_service
from taxonomy_agent.services.mp import artifacts as mp_artifact_service
from taxonomy_agent.services import traces as trace_service


class MapRequest(BaseModel):
    """A complete NormalizationResult plus the releases that produced it."""

    model_config = ConfigDict(extra="forbid")

    normalization: NormalizationResult = Field(description="Complete typed result returned by the normalization API")
    parser_release: int = Field(ge=0, description="Parser release that produced the captures")
    normalization_release: int = Field(ge=0, description="Normalization release that produced the normalized fields")
    parser_formula_sha256: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
        description="Exact MP Parser formula revision returned by /v1/parse; required for MP map and research",
    )


class FactoryMapRequest(MapRequest):
    """A complete normalized input plus immutable record metadata required by Factory Core."""

    record_id: UUID = Field(description="Unique log-manager record identifier")
    tenant_id: UUID | NonBlank = Field(description="Tenant ownership and access-boundary identifier")
    received_timestamp: AwareDatetime = Field(description="Timestamp when the log manager accepted the record")
    raw_reference: NonBlank = Field(description="Reference to the immutable original representation")


class FactoryPersistRequest(FactoryMapRequest):
    """Exact normalized input and expected successful FactoryResult for explicit runtime persistence."""

    expected: FactoryResult = Field(description="Expected FactoryResult independently checked before archive creation")


class FactoryModuleSearchRequest(BaseModel):
    """Tenant-scoped exact-release module search with an optional synchronous materialization."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID | NonBlank = Field(description="Tenant boundary required in archive, catalog and ClickHouse")
    module_name: str = Field(description="Declared Factory module name")
    factory_release: int = Field(ge=1, description="Exact Factory release; cross-release unions are forbidden")
    received_start: AwareDatetime = Field(description="Inclusive received_timestamp boundary")
    received_before: AwareDatetime = Field(description="Exclusive received_timestamp boundary; at most 31 days after start")
    materialize: Literal["never", "auto"] = Field(
        default="never",
        description="never reads only exact ready coverage; auto builds missing or stale coverage synchronously",
    )
    filters: dict[str, object] = Field(
        default_factory=dict,
        description="At most four declared module-field equality filters",
    )
    limit: int = Field(default=100, ge=1, le=1000, description="Maximum returned rows")


class FactoryEventSearchRequest(BaseModel):
    """Tenant-scoped Core filters with complete-event assembly and optional synchronous materialization."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: UUID | NonBlank = Field(description="Tenant boundary required by Core, archive and every projection")
    record_id: UUID | None = Field(default=None, description="Optional exact record identity; otherwise a time range is required")
    received_start: AwareDatetime | None = Field(default=None, description="Inclusive received_timestamp boundary")
    received_before: AwareDatetime | None = Field(
        default=None,
        description="Exclusive received_timestamp boundary; at most 31 days after start",
    )
    event_type: NonBlank | None = Field(default=None, description="Optional canonical value matched with has(event_type, value)")
    event_severity: Literal["debug", "info", "warning", "error", "critical"] | None = Field(
        default=None,
        description="Optional exact Core severity filter",
    )
    message_contains: str | None = Field(
        default=None,
        max_length=200,
        description="Optional case-insensitive substring filter over Core message",
    )
    materialize: Literal["never", "auto"] = Field(
        default="never",
        description="never requires complete ready coverage; auto builds missing projections synchronously",
    )
    limit: int = Field(default=50, ge=1, le=100, description="Maximum complete events returned")
    offset: int = Field(default=0, ge=0, le=10000, description="Core rows skipped before complete-event assembly")


class ResearchMapRequest(MapRequest):
    """A normalized observation explicitly submitted for taxonomy authoring."""

    context: NormalizationContext | None = Field(
        default=None,
        description="Optional exact context assertion; when present it must equal normalization.context",
    )
    record_id: UUID | None = Field(default=None, description="Factory record identity required in Factory mode")
    tenant_id: UUID | NonBlank | None = Field(default=None, description="Factory tenant boundary required in Factory mode")
    received_timestamp: AwareDatetime | None = Field(default=None, description="Factory ingestion timestamp in Factory mode")
    raw_reference: NonBlank | None = Field(default=None, description="Factory immutable raw reference in Factory mode")


class SemanticRequirementCreate(BaseModel):
    """Trusted client input for one Taxonomy-owned semantic requirement."""

    model_config = ConfigDict(extra="forbid")

    causation_ids: list[str] = Field(default_factory=list, description="Ordered external causation requirement IDs")
    runtime_run_id: str | None = Field(default=None, min_length=32, max_length=32, description="External runtime run")
    factory_record: FactoryRecordMetadata | None = Field(
        default=None,
        description="Immutable Factory record identity required in Factory mode and forbidden in MP mode",
    )
    parser_id: str = Field(description="Parser scope requiring the semantic capability")
    semantic_capability: str | None = Field(default=None, description="First capability for single-field compatibility")
    expected_contract: TransformationContract | None = Field(default=None, description="Contract of the first capability")
    evidence: list[SemanticExample] = Field(
        default_factory=list,
        description="Evidence of the first capability for single-field compatibility",
    )
    capabilities: list[SemanticCapability] = Field(
        default_factory=list,
        description="All semantic fields required for this observation and parser scope",
    )
    blocking: bool = Field(default=True, description="Whether mapping must wait for this capability")
    base_parser_release: int = Field(ge=0, description="Parser release on which the capability was missing")
    base_normalization_release: int = Field(ge=0, description="Normalization release on which it was missing")
    base_taxonomy_release: int = Field(ge=0, description="Taxonomy release on which the mapping was missing")


class RequirementExecuteRequest(BaseModel):
    """Optimistic-concurrency guard for a synchronous semantic requirement resume."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int | None = Field(default=None, ge=0, description="Exact requirement revision expected by the caller")


def _runtime_run_id(request: HttpRequest | None) -> str | None:
    if request is None:
        return None
    value = request.headers.get("x-runtime-run-id", "")
    return value if len(value) == 32 and all(char in "0123456789abcdef" for char in value) else None


def _with_run_id(payload: dict, request: HttpRequest) -> dict:
    runtime_run_id = _runtime_run_id(request)
    return {**payload, **({"runtime_run_id": runtime_run_id} if runtime_run_id is not None else {})}


def create_app(
    settings: Settings | None = None,
    *,
    taxonomy_service: RuntimeMpTaxonomy | RuntimeNativeTaxonomy | None = None,
    research_runner: Callable | None = None,
    factory_research_runner: Callable | None = None,
    normalization_requirement_create: Callable | None = None,
    normalization_requirement_execute: Callable | None = None,
    normalization_maintenance_runner: Callable | None = None,
    semantic_research_runner: Callable | None = None,
    semantic_replay_runner: Callable | None = None,
    factory_persistence_service: FactoryPersistenceService | None = None,
    factory_module_search_service: FactoryModuleSearchService | None = None,
    factory_event_service: FactoryEventService | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    validate_api_mode(settings.mode, settings.target_mode)
    bearer = HTTPBearer(auto_error=False)

    def runtime_service(request: MapRequest | None = None) -> RuntimeMpTaxonomy:
        # Upstream parser/normalization releases may change while this process stays alive.
        if taxonomy_service is not None:
            return cast(RuntimeMpTaxonomy, taxonomy_service)
        if request is not None and settings.selected_target_mode == "mp":
            if request.parser_formula_sha256 is None:
                raise MpNormalizationError({
                    "ok": False,
                    "error": "invalid_tool_arguments",
                    "details": ["parser_formula_sha256 is required for MP map and research"],
                })
            service, error = build_mp_taxonomy_service(
                parser_url=settings.parser_url,
                parser_id=request.normalization.parser_id,
                raw=request.normalization.raw,
                formula_sha256=request.parser_formula_sha256,
                taxonomy=settings.selected_taxonomy,
                client=parser_client,
                current_observation=None,
            )
            if error is not None:
                raise MpNormalizationError(error)
            assert service is not None
            return service
        return RuntimeMpTaxonomy(taxonomy=settings.selected_taxonomy)

    def factory_runtime_service() -> RuntimeNativeTaxonomy:
        if taxonomy_service is not None:
            return cast(RuntimeNativeTaxonomy, taxonomy_service)
        return RuntimeNativeTaxonomy()

    def factory_persistence_runtime() -> FactoryPersistenceService:
        if factory_persistence_service is not None:
            return factory_persistence_service
        return FactoryPersistenceService.from_settings(factory_runtime_service(), settings)

    def factory_module_search_runtime() -> FactoryModuleSearchService:
        if factory_module_search_service is not None:
            return factory_module_search_service
        archive = FactoryArchiveStore(settings.factory_archive_dir)
        if settings.factory_projection_backend == "iceberg":
            iceberg = FactoryIcebergConfig.from_api_settings(settings)
            projections = FactoryIcebergProjectionStore(iceberg)
            reader = ClickHouseIcebergProjectionReader(
                host=settings.clickhouse_host,
                port=settings.clickhouse_http_port,
                username=settings.clickhouse_user,
                password=settings.clickhouse_password,
                database=settings.clickhouse_lake_database,
                iceberg=iceberg,
            )
        else:
            projections = FactoryProjectionStore(settings.factory_archive_dir)
            reader = ClickHouseProjectionReader(
                host=settings.clickhouse_host,
                port=settings.clickhouse_http_port,
                username=settings.clickhouse_user,
                password=settings.clickhouse_password,
            )
        return FactoryModuleSearchService(
            FactoryMaterializationService(factory_runtime_service(), archive, projections),
            reader,
        )

    def factory_event_runtime() -> FactoryEventService:
        if factory_event_service is not None:
            return factory_event_service
        return FactoryEventService(
            factory_runtime_service(),
            FactoryArchiveStore(settings.factory_archive_dir),
            ClickHouseFactoryCore(
                host=settings.clickhouse_host,
                port=settings.clickhouse_http_port,
                username=settings.clickhouse_user,
                password=settings.clickhouse_password,
                database=settings.clickhouse_database,
            ),
            factory_module_search_runtime(),
        )

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if settings.mode == "factory":
            factory_runtime_service().status()
        else:
            runtime_service().status()
        try:
            yield
        finally:
            normalization_client.close()
            parser_client.close()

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

    def require_mp_mode() -> None:
        if settings.mode == "factory":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"error": "config_mode_mismatch:expected=mp:actual=factory"},
            )

    @app.get("/health/live")
    def live() -> dict:
        selected = "factory" if settings.mode == "factory" else (
            cast(RuntimeMpTaxonomy, taxonomy_service).taxonomy if taxonomy_service is not None else settings.selected_taxonomy
        )
        return {"ok": True, "service": "taxonomy-agent", "taxonomy": selected, "mode": settings.mode}

    @app.get("/health/ready")
    def ready() -> dict:
        try:
            report = (
                factory_runtime_service().status()
                if settings.mode == "factory"
                else runtime_service().status()
            )
        except Exception as error:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"error": "database_not_ready", "exception_type": type(error).__name__},
            ) from error
        return {
            **report,
            "service": "taxonomy-agent",
            "mode": settings.mode,
            "target_mode": settings.selected_target_mode,
        }

    if settings.mode == "factory":
        @app.post("/v1/map", dependencies=[Depends(authorize)])
        def map_factory_normalized(request: FactoryMapRequest, http_request: HttpRequest) -> dict:
            result = factory_runtime_service().map_normalized(
                request.normalization,
                record_id=request.record_id,
                tenant_id=request.tenant_id,
                received_timestamp=request.received_timestamp,
                raw_reference=request.raw_reference,
                parser_release=request.parser_release,
                normalization_release=request.normalization_release,
            )
            return _with_run_id({**result.model_dump(mode="json"), "mode": "factory"}, http_request)

        @app.post("/v1/factory/persist", dependencies=[Depends(authorize)])
        def persist_factory_event(request: FactoryPersistRequest, http_request: HttpRequest) -> dict:
            result = factory_persistence_runtime().persist_normalized(
                request.normalization,
                record_id=request.record_id,
                tenant_id=request.tenant_id,
                received_timestamp=request.received_timestamp,
                raw_reference=request.raw_reference,
                parser_release=request.parser_release,
                normalization_release=request.normalization_release,
                expected=request.expected,
            )
            return _with_run_id(result.model_dump(mode="json"), http_request)

        @app.post("/v1/factory/modules/search", dependencies=[Depends(authorize)])
        def search_factory_module(request: FactoryModuleSearchRequest, http_request: HttpRequest) -> dict:
            try:
                result = factory_module_search_runtime().search(
                    tenant_id=request.tenant_id,
                    module_name=request.module_name,
                    factory_release=request.factory_release,
                    received_start=request.received_start,
                    received_before=request.received_before,
                    materialize=request.materialize,
                    filters=request.filters,
                    limit=request.limit,
                )
            except ValueError as error:
                return _with_run_id({"ok": False, "error": str(error), "errors": [str(error)]}, http_request)
            return _with_run_id(result.model_dump(mode="json"), http_request)

        @app.post("/v1/factory/events/search", dependencies=[Depends(authorize)])
        def search_factory_events(request: FactoryEventSearchRequest, http_request: HttpRequest) -> dict:
            try:
                result = factory_event_runtime().search(
                    tenant_id=request.tenant_id,
                    record_id=request.record_id,
                    received_start=request.received_start,
                    received_before=request.received_before,
                    event_type=request.event_type,
                    event_severity=request.event_severity,
                    message_contains=request.message_contains,
                    materialize=request.materialize,
                    limit=request.limit,
                    offset=request.offset,
                )
            except ValueError as error:
                return _with_run_id({"ok": False, "error": str(error), "errors": [str(error)]}, http_request)
            return _with_run_id(result.model_dump(mode="json"), http_request)
    else:
        @app.post("/v1/map", dependencies=[Depends(authorize), Depends(require_mp_mode)])
        def map_normalized(request: MapRequest, http_request: HttpRequest) -> dict:
            try:
                service = runtime_service(request)
            except MpNormalizationError as error:
                return _with_run_id(error.payload, http_request)
            result = service.map_normalized(
                request.normalization,
                parser_release=request.parser_release,
                normalization_release=request.normalization_release,
            )
            taxonomy_release = service.load_active().version
            mp_artifact = None
            if result.ok and settings.selected_target_mode == "mp":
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
            if result.ok and settings.selected_target_mode == "mp" and mp_artifact is None:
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
        normalized = request.normalization
        if request.context is not None and request.context != normalized.context:
            return _with_run_id({"ok": False, "error": "normalization_context_mismatch"}, http_request)
        context = normalized.context.model_dump(mode="json")
        if settings.mode == "factory":
            metadata = {
                "record_id": request.record_id,
                "tenant_id": request.tenant_id,
                "received_timestamp": request.received_timestamp,
                "raw_reference": request.raw_reference,
            }
            missing = [name for name, value in metadata.items() if value is None]
            if missing:
                return _with_run_id({"ok": False, "error": "factory_record_metadata_required", "fields": missing}, http_request)
            factory = factory_runtime_service()
            runner = factory_research_runner or AuthoringNativeTaxonomy(factory).research_normalized
            normalized = request.normalization
            trace_path = Path(settings.trace_dir) / f"{uuid4().hex}.jsonl"
            trajectory = None
            case = {}

            def persist_factory_trace(status: str, research_id: object) -> None:
                if trajectory is None:
                    return
                active = factory.load_active()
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
                    taxonomy_release=0 if active is None else active.version,
                    retention=settings.trace_retention,
                )

            trace_active = factory.load_active()
            try:
                with TrajectoryRecorder(trace_path, {
                    "source": "taxonomy_factory_api",
                    "parser_id": normalized.parser_id,
                    "runtime_run_id": _runtime_run_id(http_request),
                }, {
                    "runtime_run_id": _runtime_run_id(http_request),
                    "case_id": None,
                    "research_id": None,
                    "parser_id": normalized.parser_id,
                    "parser_release": request.parser_release,
                    "normalization_release": request.normalization_release,
                    "taxonomy_release": 0 if trace_active is None else trace_active.version,
                }) as trajectory:
                    result = runner(
                        normalized,
                        **metadata,
                        parser_release=request.parser_release,
                        normalization_release=request.normalization_release,
                        runtime_run_id=_runtime_run_id(http_request),
                        trajectory=trajectory,
                    )
            except Exception as error:
                persist_factory_trace("failed", None)
                return _with_run_id({
                    "ok": False,
                    "error": "taxonomy_authoring_failed",
                    "exception_type": type(error).__name__,
                    "trace_id": None if trajectory is None else trajectory.trace_id,
                }, http_request)
            case = result.get("case") or {}
            if result.get("error") == "factory_semantic_input_required":
                persist_factory_trace("running", result.get("research_id"))
                capabilities = [
                    SemanticCapability.model_validate(item)
                    for item in result.get("capabilities", [])
                ]
                active_before = factory.load_active()
                requirement = SemanticRequirement(
                    parser_id=normalized.parser_id,
                    capabilities=capabilities,
                    factory_record=FactoryRecordMetadata.model_validate(metadata),
                    base_parser_release=request.parser_release,
                    base_normalization_release=request.normalization_release,
                    base_taxonomy_release=0 if active_before is None else active_before.version,
                    runtime_run_id=_runtime_run_id(http_request),
                )
                created = requirement_service.create_requirement(requirement)
                created_requirement = created.get("requirement") or {}
                requirement_id = created_requirement.get("requirement_id")
                revision = created_requirement.get("revision")
                if not created.get("ok") or not isinstance(requirement_id, str) or not isinstance(revision, int):
                    return _with_run_id({
                        "ok": False,
                        "error": created.get("error") or "requirement_research_failed",
                        "details": created,
                        "research": result,
                    }, http_request)
                executed = requirement_service.execute_requirement(
                    requirement_id,
                    expected_revision=revision,
                    normalization_create=normalization_requirement_create or default_normalization_create,
                    normalization_execute=normalization_requirement_execute or default_normalization_execute,
                    research_runner=default_factory_semantic_research,
                    replay_runner=default_factory_semantic_replay,
                )
                current = executed.get("requirement") or {}
                if not executed.get("ok") or current.get("status") != "succeeded":
                    if executed.get("error") not in {"normalization_requirement_pending", "parser_requirement_pending"}:
                        persist_factory_trace("failed", result.get("research_id"))
                    return _with_run_id({
                        **executed,
                        "ok": False,
                        "error": executed.get("error") or "requirement_research_failed",
                        "requirement_id": requirement_id,
                        "initial_research": result,
                        "trace_id": trajectory.trace_id,
                    }, http_request)
                fresh_normalized = NormalizationResult.model_validate(
                    factory.normalization_service.normalize(
                        normalized.parser_id,
                        normalized.raw,
                        context,
                    ),
                )
                mapped = factory_runtime_service().map_normalized(
                    fresh_normalized,
                    **metadata,
                    parser_release=current["parser_release"],
                    normalization_release=current["normalization_release"],
                )
                if not mapped.ok:
                    return _with_run_id({
                        "ok": False,
                        "error": "factory_replay_failed",
                        "requirement_id": requirement_id,
                        "mapping": mapped.model_dump(mode="json"),
                    }, http_request)
                checkpoint = current.get("checkpoint") or {}
                persist_factory_trace("succeeded", checkpoint.get("research_id"))
                return _with_run_id({
                    **mapped.model_dump(mode="json"),
                    "case_id": checkpoint.get("case_id"),
                    "research_id": checkpoint.get("research_id"),
                    "decision": "semantic_requirement",
                    "active_release": current["taxonomy_release"],
                    "open_feedback": len(list_feedback("open")),
                    "mapping": mapped.model_dump(mode="json"),
                    "requirement_id": requirement_id,
                    "requirement": current,
                    "research": {"initial": result, "requirement": executed},
                    "trace_id": trajectory.trace_id,
                }, http_request)
            if not result.get("ok"):
                persist_factory_trace("failed", result.get("research_id"))
                return _with_run_id({
                    "ok": False,
                    "error": result.get("error") or "taxonomy_authoring_failed",
                    "case_id": case.get("case_id"),
                    "research_id": result.get("research_id"),
                    "trace_id": trajectory.trace_id,
                    "research": result,
                }, http_request)
            mapped = factory_runtime_service().map_normalized(
                normalized,
                **metadata,
                parser_release=request.parser_release,
                normalization_release=request.normalization_release,
            )
            persist_factory_trace("succeeded" if mapped.ok else "failed", result.get("research_id"))
            active = factory_runtime_service().load_active()
            submitted = (case.get("form") or {}).get("submitted_result") or {}
            publish = result.get("publish") or {}
            return _with_run_id({
                **mapped.model_dump(mode="json"),
                "case_id": case.get("case_id"),
                "research_id": result.get("research_id"),
                "decision": submitted.get("verdict"),
                "active_release": publish.get("version") or (None if active is None else active.version),
                "open_feedback": len(list_feedback("open")),
                "mapping": mapped.model_dump(mode="json"),
                "research": result,
                "trace_id": trajectory.trace_id,
            }, http_request)
        try:
            service = runtime_service(request)
        except MpNormalizationError as error:
            return _with_run_id(error.payload, http_request)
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
            service = runtime_service(request)
        runner = research_runner or AuthoringMpTaxonomy(service).research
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

        trace_active = service.load_active()
        try:
            with TrajectoryRecorder(trace_path, {
                "source": "taxonomy_api",
                "parser_id": normalized.parser_id,
                "runtime_run_id": _runtime_run_id(http_request),
            }, {
                "runtime_run_id": _runtime_run_id(http_request),
                "case_id": case.get("case_id"),
                "research_id": None,
                "parser_id": normalized.parser_id,
                "parser_release": request.parser_release,
                "normalization_release": request.normalization_release,
                "taxonomy_release": trace_active.version,
            }) as trajectory:
                result = runner(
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
                    target_mode=settings.selected_target_mode,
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
        if mapped.ok and settings.selected_target_mode == "mp":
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

    def default_semantic_research(current: SemanticRequirement, checkpoint: Callable[[dict], None]) -> dict:
        maintenance = (normalization_maintenance_runner or default_normalization_maintenance)(current.runtime_run_id)
        if not maintenance.get("ok"):
            return {
                "ok": False,
                "error": "normalization_maintenance_failed",
                "maintenance": maintenance,
            }
        service = runtime_service()
        stale_mappings = [
            item.parser_id
            for item in getattr(service.load_active(), "mappings", [])
            if item.normalization_release != service.normalization_service.snapshot.version
        ]
        if stale_mappings:
            mapping_maintenance = service.refresh_normalization_release()
            if not mapping_maintenance.get("ok"):
                return {
                    "ok": False,
                    "error": "taxonomy_maintenance_failed",
                    "stale_mappings": stale_mappings,
                    "maintenance": mapping_maintenance,
                }
            service = runtime_service()
        runner = research_runner or AuthoringMpTaxonomy(service).research
        first = current.evidence[0]
        first_context = first.context.model_dump(mode="json") if first.context is not None else {}
        case = service.start_case(current.parser_id, first.raw, first_context)
        checkpoint({"stage": "case_started", "case_id": case["case_id"]})
        trace_path = Path(settings.trace_dir) / f"{uuid4().hex}.jsonl"
        result = None
        trajectory = None
        trace_active = service.load_active()
        try:
            with TrajectoryRecorder(trace_path, {
                "source": "taxonomy_requirement",
                "runtime_run_id": current.runtime_run_id,
                "requirement_id": current.requirement_id,
            }, {
                "runtime_run_id": current.runtime_run_id,
                "case_id": case["case_id"],
                "research_id": None,
                "parser_id": current.parser_id,
                "parser_release": service.normalization_service.parser_snapshot.version,
                "normalization_release": service.normalization_service.snapshot.version,
                "taxonomy_release": trace_active.version,
            }) as trajectory:
                result = runner(
                    current.parser_id,
                    first.raw,
                    task=(
                        "Resolve this typed semantic requirement through the existing taxonomy mapping and "
                        "release gates; reuse the actual normalized field selected by Normalization and do not "
                        "change parser definitions: "
                        + json.dumps(current.model_dump(mode="json"), ensure_ascii=False)
                    ),
                    context=first_context,
                    case_id=case["case_id"],
                    allow_save=True,
                    allow_publish=True,
                    trajectory=trajectory,
                    target_mode=settings.selected_target_mode,
                    runtime_run_id=current.runtime_run_id,
                )
        finally:
            if trajectory is not None:
                trace_service.save_from_file(
                    trace_id=trajectory.trace_id,
                    path=trace_path,
                    runtime_run_id=current.runtime_run_id,
                    case_id=case["case_id"],
                    research_id=None if result is None else str(result.get("research_id")),
                    parser_id=current.parser_id,
                    status="succeeded" if result and result.get("ok") else "failed",
                    parser_release=service.normalization_service.parser_snapshot.version,
                    normalization_release=service.normalization_service.snapshot.version,
                    taxonomy_release=service.load_active().version,
                    retention=settings.trace_retention,
                )
        if result is None:
            return {"ok": False, "error": "requirement_research_failed"}
        if not result.get("ok"):
            return result
        return {
            "ok": True,
            "taxonomy_release": service.load_active().version,
            "case_id": case["case_id"],
            "research_id": result.get("research_id"),
            "draft_id": (result.get("draft") or {}).get("draft_id"),
            "publish": result.get("publish"),
        }

    def default_semantic_replay(current: SemanticRequirement, taxonomy_release: int) -> dict:
        service = runtime_service()
        active = service.load_active()
        if active is None or active.version != taxonomy_release:
            return {
                "ok": False,
                "error": "requirement_release_mismatch",
                "expected": taxonomy_release,
                "actual": None if active is None else active.version,
            }
        normalization_field = current.normalization_field
        if normalization_field is None:
            return {"ok": False, "error": "requirement_readback_required"}
        upstream_fields = {
            item["capability"]: item["field"]
            for item in current.checkpoint.get("upstream_readback", {}).get("capabilities", [])
            if isinstance(item.get("capability"), str) and isinstance(item.get("field"), str)
        }
        cases = []
        for capability in current.capabilities:
            field = (
                current.checkpoint.get("capabilities", {}).get(capability.semantic_capability, {}).get("field")
                or upstream_fields.get(capability.semantic_capability)
                or normalization_field
            )
            for example in capability.evidence:
                normalized = NormalizationResult.model_validate(
                    service.normalization_service.normalize(
                        current.parser_id,
                        example.raw,
                        example.context.model_dump(mode="json") if example.context is not None else {},
                    ),
                )
                mapped = service.map_normalized(
                    normalized,
                    parser_release=current.parser_release,
                    normalization_release=current.normalization_release,
                )
                if not mapped.ok or not factory_requirement_service.same_value(
                    normalized.normalized.get(field), example.value,
                ):
                    return {
                        "ok": False,
                        "error": "requirement_replay_failed",
                        "capability": capability.semantic_capability,
                        "expected": example.value,
                        "actual": normalized.normalized.get(field),
                        "mapping_errors": mapped.errors,
                    }
                cases.append({
                    "capability": capability.semantic_capability,
                    "field": field,
                    "event": mapped.event,
                    "lineage": [item.model_dump(mode="json") for item in mapped.lineage],
                })
        return {"ok": True, "readback": {"taxonomy_release": taxonomy_release, "cases": cases}}

    def default_factory_semantic_research(current: SemanticRequirement, checkpoint: Callable[[dict], None]) -> dict:
        maintenance = (normalization_maintenance_runner or default_normalization_maintenance)(current.runtime_run_id)
        if not maintenance.get("ok"):
            return {"ok": False, "error": "normalization_maintenance_failed", "maintenance": maintenance}
        factory = factory_runtime_service()
        runner = factory_research_runner or AuthoringNativeTaxonomy(factory).research_normalized
        trace_path = Path(settings.trace_dir) / f"{uuid4().hex}.jsonl"
        trace_active = factory.load_active()
        with TrajectoryRecorder(trace_path, {
            "source": "taxonomy_factory_requirement",
            "runtime_run_id": current.runtime_run_id,
            "requirement_id": current.requirement_id,
        }, {
            "runtime_run_id": current.runtime_run_id,
            "case_id": None,
            "research_id": None,
            "parser_id": current.parser_id,
            "parser_release": current.parser_release,
            "normalization_release": current.normalization_release,
            "taxonomy_release": 0 if trace_active is None else trace_active.version,
        }) as trajectory:
            result = factory_requirement_service.research_requirement(
                factory,
                current,
                runner=runner,
                trajectory=trajectory,
            )
        active = factory.load_active()
        trace_service.save_from_file(
            trace_id=trajectory.trace_id,
            path=trace_path,
            runtime_run_id=current.runtime_run_id,
            case_id=result.get("case_id"),
            research_id=None if result.get("research_id") is None else str(result["research_id"]),
            parser_id=current.parser_id,
            status=(
                "succeeded"
                if result.get("ok")
                else "running" if result.get("error") == "factory_semantic_input_required" else "failed"
            ),
            parser_release=factory.normalization_service.parser_snapshot.version,
            normalization_release=factory.normalization_service.snapshot.version,
            taxonomy_release=0 if active is None else active.version,
            retention=settings.trace_retention,
        )
        return result

    def default_factory_semantic_replay(current: SemanticRequirement, taxonomy_release: int) -> dict:
        return factory_requirement_service.replay_requirement(
            current,
            taxonomy_release,
            factory_runtime_service(),
        )

    normalization_client = httpx.Client(
        timeout=3600,
        headers={"Authorization": f"Bearer {settings.bearer_token}"} if settings.bearer_token else {},
    )
    parser_client = httpx.Client(
        timeout=120,
        headers={"Authorization": f"Bearer {settings.bearer_token}"} if settings.bearer_token else {},
    )

    def default_normalization_maintenance(runtime_run_id: str | None) -> dict:
        try:
            response = normalization_client.post(
                f"{settings.normalization_url.rstrip('/')}/v1/maintenance/refresh-parser-pins",
                headers={"X-Runtime-Run-Id": runtime_run_id} if runtime_run_id else None,
            )
            return response.json()
        except (httpx.HTTPError, ValueError) as error:
            return {
                "ok": False,
                "error": "normalization_maintenance_failed",
                "exception_type": type(error).__name__,
            }

    def default_normalization_create(payload: dict) -> dict:
        try:
            runtime_run_id = payload.get("runtime_run_id")
            response = normalization_client.post(
                f"{settings.normalization_url.rstrip('/')}/v1/requirements",
                json=payload,
                headers={"X-Runtime-Run-Id": runtime_run_id} if isinstance(runtime_run_id, str) else None,
            )
            return response.json()
        except (httpx.HTTPError, ValueError) as error:
            return {"ok": False, "error": "requirement_research_failed", "exception_type": type(error).__name__}

    def default_normalization_execute(requirement_id: str, expected_revision: int | None, runtime_run_id: str | None) -> dict:
        try:
            response = normalization_client.post(
                f"{settings.normalization_url.rstrip('/')}/v1/requirements/{requirement_id}/execute",
                json={"expected_revision": expected_revision},
                headers={"X-Runtime-Run-Id": runtime_run_id} if runtime_run_id else None,
            )
            return response.json()
        except (httpx.HTTPError, ValueError) as error:
            return {"ok": False, "error": "requirement_research_failed", "exception_type": type(error).__name__}

    @app.post("/v1/requirements/discover", dependencies=[Depends(authorize)])
    def discover_requirement(request: ResearchMapRequest, http_request: HttpRequest) -> dict:
        if settings.mode == "factory":
            metadata = {
                "record_id": request.record_id,
                "tenant_id": request.tenant_id,
                "received_timestamp": request.received_timestamp,
                "raw_reference": request.raw_reference,
            }
            if any(value is None for value in metadata.values()):
                return _with_run_id({"ok": False, "error": "factory_record_metadata_required"}, http_request)
            result = factory_requirement_service.discover_semantic_input(
                factory_runtime_service(),
                request.normalization,
                factory_record=FactoryRecordMetadata.model_validate(metadata),
                parser_release=request.parser_release,
                normalization_release=request.normalization_release,
            )
        else:
            result = runtime_service().discover_semantic_input(
                request.normalization,
                parser_release=request.parser_release,
                normalization_release=request.normalization_release,
            )
        return _with_run_id(result, http_request)

    @app.post("/v1/requirements", dependencies=[Depends(authorize)])
    def create_requirement(request: SemanticRequirementCreate, http_request: HttpRequest) -> dict:
        runtime_run_id = _runtime_run_id(http_request)
        if runtime_run_id is not None and request.runtime_run_id not in {None, runtime_run_id}:
            return {"ok": False, "error": "requirement_conflict"}
        if settings.mode == "factory" and request.factory_record is None:
            return _with_run_id({"ok": False, "error": "factory_record_metadata_required"}, http_request)
        if settings.mode == "mp" and request.factory_record is not None:
            return {"ok": False, "error": "config_mode_mismatch:expected=factory:actual=mp"}
        requirement = SemanticRequirement(
            **request.model_dump(exclude={"runtime_run_id"}),
            runtime_run_id=runtime_run_id or request.runtime_run_id,
        )
        return _with_run_id(requirement_service.create_requirement(requirement), http_request)

    @app.get("/v1/requirements", dependencies=[Depends(authorize)])
    def list_requirements(status: str | None = None, runtime_run_id: str | None = None, limit: int = 100) -> dict:
        items = requirement_service.list_requirements(status=status, runtime_run_id=runtime_run_id, limit=limit)
        return {"ok": True, "items": items, "total": len(items)}

    @app.get("/v1/requirements/{requirement_id}", dependencies=[Depends(authorize)])
    def get_requirement(requirement_id: str) -> dict:
        item = requirement_service.get_requirement(requirement_id)
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "requirement_not_found", "requirement_id": requirement_id},
            )
        return {"ok": True, "requirement": item}

    @app.post("/v1/requirements/{requirement_id}/execute", dependencies=[Depends(authorize)])
    def execute_requirement(requirement_id: str, request: RequirementExecuteRequest) -> dict:
        default_research = default_factory_semantic_research if settings.mode == "factory" else default_semantic_research
        default_replay = default_factory_semantic_replay if settings.mode == "factory" else default_semantic_replay
        return requirement_service.execute_requirement(
            requirement_id,
            expected_revision=request.expected_revision,
            normalization_create=normalization_requirement_create or default_normalization_create,
            normalization_execute=normalization_requirement_execute or default_normalization_execute,
            research_runner=semantic_research_runner or default_research,
            replay_runner=semantic_replay_runner or default_replay,
        )

    def required_artifact(artifact_id: str) -> MpXpArtifact:
        artifact = mp_artifact_service.get_mp_artifact(artifact_id)
        if artifact is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "taxonomy_mp_artifact_not_found", "artifact_id": artifact_id},
            )
        return artifact

    @app.get("/v1/mp-artifacts", dependencies=[Depends(authorize), Depends(require_mp_mode)])
    def list_artifacts(runtime_run_id: str | None = None, parser_id: str | None = None, limit: int = 50) -> dict:
        items = mp_artifact_service.list_mp_artifacts(
            runtime_run_id=runtime_run_id,
            parser_id=parser_id,
            limit=max(1, min(limit, 100)),
        )
        return {"ok": True, "items": items, "total": len(items)}

    @app.get("/v1/mp-artifacts/latest-formulas", dependencies=[Depends(authorize), Depends(require_mp_mode)])
    def latest_formulas() -> dict:
        items = mp_artifact_service.list_latest_mp_formulas()
        return {"ok": True, "items": items, "total": len(items)}

    @app.get("/v1/mp-artifacts/{artifact_id}", dependencies=[Depends(authorize), Depends(require_mp_mode)])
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

    @app.get("/v1/mp-artifacts/{artifact_id}/formula.xp", dependencies=[Depends(authorize), Depends(require_mp_mode)])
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

    @app.get("/v1/mp-artifacts/{artifact_id}/formulas_graph.json", dependencies=[Depends(authorize), Depends(require_mp_mode)])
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

    @app.get("/v1/mp-artifacts/{artifact_id}/validation.json", dependencies=[Depends(authorize), Depends(require_mp_mode)])
    def download_validation(artifact_id: str) -> JSONResponse:
        artifact = required_artifact(artifact_id)
        return JSONResponse(
            content=artifact.validation,
            headers={"Content-Disposition": 'attachment; filename="validation.json"'},
        )

    @app.get("/v1/mp-artifacts/{artifact_id}/package.zip", dependencies=[Depends(authorize), Depends(require_mp_mode)])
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
            taxonomy=settings.taxonomy if settings.mode == "factory" else settings.selected_taxonomy,
            taxonomy_service=factory_runtime_service() if settings.mode == "factory" else runtime_service(),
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
        if settings.mode == "factory":
            items = list_feedback(status)
            return {"ok": True, "items": items, "total": len(items)}
        return runtime_service().feedback(status)

    @app.get("/v1/registry/summary", dependencies=[Depends(authorize)])
    def registry_summary() -> dict:
        return factory_runtime_service().status() if settings.mode == "factory" else runtime_service().status()

    @app.get("/v1/config", dependencies=[Depends(authorize)])
    def runtime_config() -> dict:
        return {"ok": True, "settings": settings.public_dict()}

    return app


def main() -> None:
    settings = Settings.from_env()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
