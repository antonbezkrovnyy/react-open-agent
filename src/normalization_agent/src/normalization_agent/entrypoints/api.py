"""Synchronous deterministic Normalization HTTP runtime over active releases."""

from collections.abc import Callable
from contextlib import asynccontextmanager
import hmac
import json
import logging
from pathlib import Path
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request as HttpRequest, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
import uvicorn

from normalization_agent.services.authoring import AuthoringNormalization
from normalization_agent.services.traces import durable_trajectory as TrajectoryRecorder
from normalization_agent import agent as normalization_agent
from normalization_agent.agent import dream as dream_agent
from normalization_agent.config import Settings
from normalization_agent.domain.mp.parser import MpParserDefinition, MpParserSnapshot
from normalization_agent.services.mp.snapshot import parse_observation
from normalization_agent.domain.models.registry import NormalizationContext, NormalizationResult, NormalizationSnapshot
from normalization_agent.domain.models.transformations import (
    SemanticCapability,
    SemanticExample,
    TransformationContract,
    TransformationRequirement,
)
from normalization_agent.services import transformations as requirement_service
from normalization_agent.services.runtime import NormalizationRuntimeBase, runtime_class_for_mode
from normalization_agent.services import analysis as analysis_service
from normalization_agent.services import traces as trace_service
from normalization_agent.services.workbench import normalization_work  # noqa: F401  # public test seam


class NormalizeRequest(BaseModel):
    """Parser output and observation context accepted by the normalization runtime."""

    model_config = ConfigDict(extra="forbid")

    raw: str = Field(min_length=1, description="Exact RAW processed by the parser")
    parser_id: str = Field(min_length=1, description="Parser selected by global dispatch or by the caller")
    context: dict = Field(default_factory=dict, description="Timezone, reference time and rollover context")
    parser_release: int | None = Field(default=None, ge=0, description="Parser release returned by /v1/parse")
    parser_family: str | None = Field(default=None, description="MP Parser family returned by /v1/parse")
    parser_formula_sha256: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
        description="Exact MP formula revision returned by /v1/parse",
    )
    captures: dict | None = Field(default=None, description="Optional parser captures to verify against a fresh execution")
    trace: list[dict] | None = Field(default=None, description="Optional parser trace to verify against a fresh execution")


class ResearchRequest(BaseModel):
    """One parsed observation explicitly submitted for normalization authoring."""

    model_config = ConfigDict(extra="forbid")

    raw: str = Field(min_length=1, description="Exact RAW proven by the parser")
    parser_id: str = Field(min_length=1, description="Parser selected for this observation")
    context: dict = Field(default_factory=dict, description="Observation context preserved through authoring and replay")
    parser_release: int | None = Field(default=None, ge=0, description="Native Parser release that proved the captures")
    parser_family: str | None = Field(default=None, description="MP Parser family returned by /v1/parse")
    parser_formula_sha256: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
        description="Exact MP formula revision that proved the captures",
    )
    captures: dict | None = Field(default=None, description="MP Parser-owned captures from official replay")


class TransformationRequirementCreate(BaseModel):
    """Trusted Taxonomy input for one Normalization-owned semantic requirement."""

    model_config = ConfigDict(extra="forbid")

    parent_requirement_id: str | None = Field(default=None, description="Taxonomy semantic requirement identity")
    causation_ids: list[str] = Field(default_factory=list, description="Ordered root and intermediate requirement IDs")
    runtime_run_id: str | None = Field(default=None, min_length=32, max_length=32, description="External runtime run")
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
    blocking: bool = Field(default=True, description="Whether Taxonomy must wait for this capability")
    base_parser_release: int = Field(ge=0, description="Parser release on which the capability was missing")
    base_normalization_release: int = Field(ge=0, description="Normalization release on which it was missing")


class RequirementExecuteRequest(BaseModel):
    """Optimistic-concurrency guard for a synchronous transformation resume."""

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


API_LOGGER = logging.getLogger("normalization_agent.api")


def _log_http_request(request: HttpRequest, runtime_run_id: str, **fields: object) -> None:
    API_LOGGER.info(json.dumps({
        "event": "normalization_http_request",
        "runtime_run_id": runtime_run_id,
        "method": request.method,
        "path": request.url.path,
        **fields,
    }, ensure_ascii=False))


def create_app(
    settings: Settings | None = None,
    *,
    normalization_service: NormalizationRuntimeBase | None = None,
    research_runner: Callable | None = None,
    capability_resolver: Callable | None = None,
    parser_requirement_create: Callable | None = None,
    parser_requirement_execute: Callable | None = None,
    transformation_research_runner: Callable | None = None,
    transformation_replay_runner: Callable | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    bearer = HTTPBearer(auto_error=False)

    def runtime_service(parser_snapshot=None) -> NormalizationRuntimeBase:
        # Releases can be published by a separate authoring process after this API starts.
        if normalization_service is not None:
            return normalization_service
        runtime_type = runtime_class_for_mode(settings.mode)
        if parser_snapshot is not None:
            return runtime_type(parser_snapshot)
        return runtime_type()

    def request_service(request, *, allow_rebind: bool = False):
        if settings.mode != "mp":
            return runtime_service(), None
        try:
            snapshot = MpParserSnapshot.from_observation(
                parser_id=request.parser_id,
                family=request.parser_family or "",
                formula_sha256=request.parser_formula_sha256 or "",
                raw=request.raw,
                observation=request.captures or {},
            )
        except ValidationError as error:
            return None, {
                "ok": False,
                "error": "invalid_tool_arguments",
                "details": json.loads(error.json()),
            }
        completed, contract_error = complete_mp_snapshot(request, snapshot, allow_rebind=allow_rebind)
        if contract_error is not None:
            return None, contract_error
        return runtime_service(completed), None

    def complete_mp_snapshot(request, snapshot: MpParserSnapshot, *, allow_rebind: bool = False):
        service = runtime_service()
        parsers = {parser.parser_id: parser for parser in snapshot.parsers}
        for profile in service.snapshot.normalization_profiles:
            current = profile.parser_id == request.parser_id
            formula_sha256 = request.parser_formula_sha256 if current else profile.parser_schema_version
            if current and not allow_rebind and formula_sha256 != profile.parser_schema_version:
                return None, {
                    "ok": False,
                    "error": "normalization_mp_profile_stale",
                    "parser_id": profile.parser_id,
                    "formula_sha256": profile.parser_schema_version,
                }
            existing = parsers.get(profile.parser_id)
            observations = {}
            family = existing.family if existing is not None else ""
            evidence_raws = sorted({case.raw for case in profile.evidence} | ({request.raw} if current else set()))
            for raw in evidence_raws:
                if (
                    existing is not None
                    and existing.formula_sha256 == formula_sha256
                    and raw in existing.observations
                ):
                    observations[raw] = existing.observations[raw]
                    continue
                observation, observation_error = parse_observation(
                    parser_url=settings.parser_url,
                    parser_id=profile.parser_id,
                    raw=raw,
                    formula_sha256=formula_sha256,
                    client=parser_client,
                )
                if observation_error is not None:
                    if observation_error.get("error") == "mp_parser_formula_not_found":
                        return None, {
                            "ok": False,
                            "error": "normalization_mp_profile_stale",
                            "parser_id": profile.parser_id,
                            "formula_sha256": formula_sha256,
                        }
                    return None, observation_error
                assert observation is not None
                family = observation.get("family") or family
                observations[raw] = observation["observation"]
            if not observations or not formula_sha256:
                return None, {"ok": False, "error": "normalization_maintenance_failed", "parser_id": profile.parser_id}
            raw = request.raw if current else profile.evidence[0].raw
            parsers[profile.parser_id] = MpParserDefinition.from_observation(
                parser_id=profile.parser_id,
                family=family,
                formula_sha256=formula_sha256,
                raw=raw,
                observation=observations[raw],
                observations=observations,
            )
        return snapshot.model_copy(update={"parsers": list(parsers.values())}), None

    def refresh_mp_parser_schema(request: ResearchRequest) -> dict | None:
        if settings.mode != "mp":
            return None
        service, contract_error = request_service(request, allow_rebind=True)
        if contract_error is not None:
            return contract_error
        assert service is not None
        current_hash = request.parser_formula_sha256
        profiles = [profile for profile in service.snapshot.normalization_profiles if profile.parser_id == request.parser_id]
        if not profiles or all(profile.parser_schema_version == current_hash for profile in profiles):
            return None
        refreshed = runtime_service(service.parser_snapshot)
        candidate = service.snapshot.model_copy(update={
            "normalization_profiles": [
                profile.model_copy(update={"parser_schema_version": current_hash})
                if profile.parser_id == request.parser_id else profile
                for profile in service.snapshot.normalization_profiles
            ],
        })
        saved = refreshed.save_draft(candidate.model_dump(mode="json"))
        if not saved.get("ok"):
            return {"ok": False, "error": "normalization_maintenance_failed", "save": saved}
        published = refreshed.publish_draft(saved["draft_id"])
        if not published.get("ok"):
            return {"ok": False, "error": "normalization_maintenance_failed", "publish": published}
        normalized = refreshed.normalize(request.parser_id, request.raw, request.context)
        if not normalized.get("ok"):
            return {"ok": False, "error": "normalization_maintenance_failed", "normalization": normalized}
        return {
            "ok": True,
            "service": refreshed,
            "draft": saved,
            "publish": published,
            "normalization": normalized,
        }

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        runtime_service().status()
        try:
            yield
        finally:
            parser_client.close()

    app = FastAPI(
        title="Normalization Agent Runtime API",
        version="1.0.0",
        lifespan=lifespan,
        description="Deterministic active-release normalization; no LLM calls are made by this API.",
    )

    @app.middleware("http")
    async def propagate_runtime_run_id(request: HttpRequest, call_next):
        runtime_run_id = _runtime_run_id(request)
        try:
            response = await call_next(request)
        except Exception as error:
            if runtime_run_id is not None:
                _log_http_request(
                    request,
                    runtime_run_id,
                    outcome="exception",
                    exception_type=type(error).__name__,
                )
            raise
        if runtime_run_id is not None:
            response.headers["X-Runtime-Run-Id"] = runtime_run_id
            _log_http_request(request, runtime_run_id, outcome="response", status_code=response.status_code)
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
        return {**report, "service": "normalization-agent", "target_mode": settings.mode}

    @app.post("/v1/normalize", dependencies=[Depends(authorize)])
    def normalize(request: NormalizeRequest, http_request: HttpRequest) -> dict:
        if settings.mode == "mp":
            active_profiles = getattr(runtime_service().snapshot, "normalization_profiles", [])
            if not any(profile.parser_id == request.parser_id for profile in active_profiles):
                return _with_run_id({
                    "ok": False,
                    "error": "normalization_profile_not_found",
                    "parser_id": request.parser_id,
                }, http_request)
        service, contract_error = request_service(request)
        if contract_error is not None:
            return _with_run_id(contract_error, http_request)
        assert service is not None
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
        service, contract_error = request_service(request, allow_rebind=True)
        if contract_error is not None:
            return _with_run_id(contract_error, http_request)
        refreshed = refresh_mp_parser_schema(request)
        if refreshed is not None:
            if not refreshed.get("ok"):
                return _with_run_id(refreshed, http_request)
            normalized = refreshed["normalization"]
            return _with_run_id({
                "ok": True,
                "case_id": None,
                "research_id": None,
                "trace_id": None,
                "decision": "rebind",
                "draft": refreshed["draft"],
                "publish": refreshed["publish"],
                "normalization": {
                    **normalized,
                    "parser_release": 0,
                    "normalization_release": refreshed["service"].snapshot.version,
                },
                "active_release": refreshed["service"].snapshot.version,
                "open_feedback": refreshed["service"].feedback("open")["total"],
            }, http_request)
        assert service is not None
        parser_release = service.parser_snapshot.version
        if settings.mode != "mp" and request.parser_release is None:
            return {"ok": False, "error": "invalid_tool_arguments", "details": ["parser_release is required in native mode"]
            }
        if request.parser_release is not None and request.parser_release != parser_release:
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
            maintenance = service.dream(apply=True, runner=dream_agent.run_dream)
            if not maintenance.get("application", {}).get("ok"):
                return {
                    "ok": False,
                    "error": "normalization_maintenance_failed",
                    "stale_profiles": stale_profiles,
                    "maintenance": maintenance,
                }
            service, contract_error = request_service(request, allow_rebind=True)
            if contract_error is not None:
                return _with_run_id(contract_error, http_request)
            assert service is not None
            parser_release = service.parser_snapshot.version
            if request.parser_release is not None and request.parser_release != parser_release:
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
            }, {
                "runtime_run_id": _runtime_run_id(http_request),
                "case_id": None,
                "research_id": None,
                "parser_id": request.parser_id,
                "parser_release": parser_release,
                "normalization_release": service.snapshot.version,
            }) as trajectory:
                case = service.start_case(request.parser_id, request.raw, request.context)

                def invoke(message, raw, parser_id, work, **kwargs):
                    return runner(
                        message,
                        raw,
                        parser_id,
                        work,
                        parser_snapshot=kwargs["parser_snapshot"],
                        normalization_snapshot=kwargs["normalization_snapshot"],
                        context=kwargs["context"],
                        allow_save=kwargs["allow_save"],
                        allow_publish=kwargs["allow_publish"],
                        case_id=kwargs["case_id"],
                        trajectory=trajectory,
                        target_mode=settings.mode,
                    )

                ingest_result = service.ingest(request.parser_id, request.raw, request.context)
                if not ingest_result.get("ok") or "evidence" not in ingest_result:
                    persist_trace("failed", None, service.snapshot.version)
                    return _with_run_id({
                        "ok": False,
                        "error": "normalization_evidence_capture_failed",
                        "details": {key: value for key, value in ingest_result.items() if key != "evidence"},
                    }, http_request)
                result = AuthoringNormalization(service).research(
                    ingest_result["evidence"]["evidence_id"],
                    "Research this parsed observation, create or extend its normalization profile using the existing "
                    "registry contracts, submit the case, and let the controller validate and publish the exact "
                    "candidate. Do not change parser definitions.",
                    invoke,
                    save=True,
                    publish=True,
                    case=case,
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
            if result.get("exception_type") is not None:
                return {
                    "ok": False,
                    "error": "normalization_authoring_failed",
                    "exception_type": result["exception_type"],
                    "case_id": case_id,
                }
            return {
                "ok": False,
                "error": result.get("error") or "normalization_authoring_failed",
                "case_id": case_id,
                "research_id": result.get("research_id"),
                "trace_id": trajectory.trace_id,
                "research": result,
            }
        fresh, contract_error = request_service(request, allow_rebind=True)
        if contract_error is not None:
            return _with_run_id(contract_error, http_request)
        assert fresh is not None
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

    @app.post("/v1/maintenance/refresh-parser-pins", dependencies=[Depends(authorize)])
    def refresh_parser_pins(http_request: HttpRequest) -> dict:
        service = runtime_service()
        stale_profiles = [
            profile.parser_id
            for profile in getattr(service.snapshot, "normalization_profiles", [])
            if profile.parser_release != service.parser_snapshot.version
        ]
        if not stale_profiles:
            return _with_run_id({
                "ok": True,
                "status": "unchanged",
                "active_release": service.snapshot.version,
                "parser_release": service.parser_snapshot.version,
                "refreshed_profiles": [],
            }, http_request)
        maintenance = service.dream(apply=True, runner=dream_agent.run_dream)
        if not maintenance.get("application", {}).get("ok"):
            return {
                "ok": False,
                "error": "normalization_maintenance_failed",
                "stale_profiles": stale_profiles,
                "maintenance": maintenance,
            }
        fresh = runtime_service()
        return _with_run_id({
            "ok": True,
            "status": "refreshed",
            "active_release": fresh.snapshot.version,
            "parser_release": fresh.parser_snapshot.version,
            "refreshed_profiles": stale_profiles,
            "maintenance": maintenance,
        }, http_request)

    def capability_name(value: str) -> str:
        normalized = "".join(char if char.isalnum() else "_" for char in value.lower()).strip("_")
        while "__" in normalized:
            normalized = normalized.replace("__", "_")
        return normalized

    def default_capability_resolver(current: TransformationRequirement) -> dict:
        service = runtime_service()
        required = capability_name(current.primary_capability)
        candidates = [required]
        for field in service.snapshot.normalization_fields:
            names = {capability_name(field.name), *(capability_name(alias) for alias in field.aliases)}
            if required in names and field.name not in candidates:
                candidates.append(field.name)
        proof = requirement_service.prove_capability(
            service,
            current.capabilities[0],
            parser_id=current.parser_id,
            candidates=candidates,
        )
        if proof["field"] is not None:
            return {
                "satisfied": True,
                "field": proof["field"],
                "parser_release": service.parser_snapshot.version,
                "normalization_release": service.snapshot.version,
            }
        return {
            "satisfied": False,
            "field": candidates[0],
            "expected_contract": current.primary_contract.model_dump(mode="json"),
            "capture_proven": proof["capture_proven"],
            "parser_release": service.parser_snapshot.version,
        }

    def default_transformation_research(current: TransformationRequirement, checkpoint: Callable[[dict], None]) -> dict:
        service = runtime_service()
        stale_profiles = [
            profile.parser_id
            for profile in getattr(service.snapshot, "normalization_profiles", [])
            if profile.parser_release != service.parser_snapshot.version
        ]
        if stale_profiles:
            maintenance = service.dream(apply=True, runner=dream_agent.run_dream)
            if not maintenance.get("application", {}).get("ok"):
                return {
                    "ok": False,
                    "error": "normalization_maintenance_failed",
                    "stale_profiles": stale_profiles,
                    "maintenance": maintenance,
                }
            service = runtime_service()
        runner = research_runner or normalization_agent.suggest
        first = current.evidence[0]
        first_context = first.context.model_dump(mode="json") if first.context is not None else {}
        case = service.start_case(current.parser_id, first.raw, first_context)
        checkpoint({"stage": "case_started", "case_id": case["case_id"]})
        task = (
            "Resolve this typed semantic transformation requirement through existing registry contracts: "
            + json.dumps(current.model_dump(mode="json"), ensure_ascii=False)
        )

        def actual_fields_for(service: NormalizationRuntimeBase) -> dict[str, str | None]:
            return {
                capability.semantic_capability: requirement_service.prove_capability(
                    service,
                    capability,
                    parser_id=current.parser_id,
                )["field"]
                for capability in current.capabilities
            }

        def finalize_candidate(candidate_result: dict) -> dict:
            if not candidate_result.get("ok"):
                return candidate_result

            def outcome(**values) -> dict:
                return {**candidate_result, **values}

            work = candidate_result.get("work")
            if work is None and not candidate_result.get("changes"):
                work = service.snapshot.model_dump(mode="json")
            if not isinstance(work, dict):
                return outcome(ok=False, error="requirement_readback_required")
            candidate_snapshot = NormalizationSnapshot.model_validate(work).identified()
            candidate = runtime_class_for_mode(settings.mode)(service.parser_snapshot, candidate_snapshot)
            candidate_fields = actual_fields_for(candidate)
            if not all(candidate_fields.values()):
                return outcome(
                    ok=False,
                    error="requirement_readback_required",
                    normalization_release=service.snapshot.version,
                    normalization_fields=candidate_fields,
                    draft_id=(candidate_result.get("draft") or {}).get("draft_id"),
                )
            draft_id = (candidate_result.get("draft") or {}).get("draft_id")
            if not isinstance(draft_id, str) or not draft_id:
                fresh = runtime_service()
                if fresh.snapshot.content_hash() != candidate_snapshot.content_hash():
                    return outcome(ok=False, error="normalization_draft_not_created")
                actual_fields = actual_fields_for(fresh)
                actual_field = actual_fields.get(current.primary_capability)
                return outcome(
                    ok=all(actual_fields.values()),
                    error=None if all(actual_fields.values()) else "requirement_readback_required",
                    normalization_release=fresh.snapshot.version,
                    normalization_field=actual_field,
                    normalization_fields=actual_fields,
                    draft={"ok": True, "draft_id": None, "status": "unchanged"},
                )
            draft = service.get_draft(draft_id)
            if draft is None:
                return outcome(ok=False, error="normalization_draft_not_found", draft_id=draft_id)
            draft_snapshot = draft["snapshot"]
            if draft_snapshot.content_hash() != candidate_snapshot.content_hash():
                return outcome(
                    ok=False,
                    error="case_draft_changed",
                    draft_id=draft_id,
                    expected_candidate_hash=draft_snapshot.content_hash(),
                    actual_candidate_hash=candidate_snapshot.content_hash(),
                )
            publish = service.publish_draft(draft_id)
            if not publish.get("ok"):
                return outcome(
                    ok=False,
                    error=publish.get("error", "requirement_research_failed"),
                    draft_id=draft_id,
                    publish=publish,
                )
            fresh = runtime_service()
            if fresh.snapshot.version != publish.get("version"):
                return outcome(
                    ok=False,
                    error="requirement_release_mismatch",
                    normalization_release=fresh.snapshot.version,
                    expected_release=publish.get("version"),
                    draft_id=draft_id,
                    publish=publish,
                )
            actual_fields = actual_fields_for(fresh)
            actual_field = actual_fields.get(current.primary_capability)
            return outcome(
                ok=all(actual_fields.values()),
                error=None if all(actual_fields.values()) else "requirement_readback_required",
                normalization_release=fresh.snapshot.version,
                normalization_field=actual_field,
                normalization_fields=actual_fields,
                draft_id=draft_id,
                publish=publish,
            )

        trace_path = Path(settings.trace_dir) / f"{uuid4().hex}.jsonl"
        result = None
        trajectory = None
        try:
            with TrajectoryRecorder(trace_path, {
                "source": "normalization_requirement",
                "runtime_run_id": current.runtime_run_id,
                "requirement_id": current.requirement_id,
            }, {
                "runtime_run_id": current.runtime_run_id,
                "case_id": case["case_id"],
                "research_id": None,
                "parser_id": current.parser_id,
                "parser_release": service.parser_snapshot.version,
                "normalization_release": service.snapshot.version,
            }) as trajectory:
                def invoke(message, raw, parser_id, work, **kwargs):
                    return runner(
                        message,
                        raw,
                        parser_id,
                        work,
                        parser_snapshot=kwargs["parser_snapshot"],
                        normalization_snapshot=kwargs["normalization_snapshot"],
                        context=kwargs["context"],
                        allow_save=kwargs["allow_save"],
                        allow_publish=kwargs["allow_publish"],
                        case_id=kwargs["case_id"],
                        trajectory=trajectory,
                        target_mode=settings.mode,
                        required_capabilities=current.capabilities,
                    )

                result = AuthoringNormalization(service).research(
                    service.ingest(current.parser_id, first.raw, first_context)["evidence"]["evidence_id"],
                    task,
                    invoke,
                    save=True,
                    publish=False,
                    case=case,
                    finalize=finalize_candidate,
                )
        finally:
            if trajectory is not None:
                trace_service.save_from_file(
                    trace_id=trajectory.trace_id,
                    path=trace_path,
                    runtime_run_id=current.runtime_run_id,
                    case_id=case["case_id"],
                    research_id=None if result is None else result.get("research_id"),
                    parser_id=current.parser_id,
                    status="succeeded" if result and result.get("ok") else "failed",
                    parser_release=service.parser_snapshot.version,
                    normalization_release=service.snapshot.version,
                    retention=settings.trace_retention,
                )
        if result is None:
            return {"ok": False, "error": "requirement_research_failed"}
        return result

    def default_transformation_replay(current: TransformationRequirement, normalization_release: int) -> dict:
        service = runtime_service()
        if service.parser_snapshot.version != current.parser_release:
            return {
                "ok": False,
                "error": "requirement_release_mismatch",
                "expected": current.parser_release,
                "actual": service.parser_snapshot.version,
            }
        if service.snapshot.version != normalization_release:
            return {
                "ok": False,
                "error": "requirement_release_mismatch",
                "expected": normalization_release,
                "actual": service.snapshot.version,
            }
        cases = []
        for capability in current.capabilities:
            field = current.checkpoint.get("capabilities", {}).get(
                capability.semantic_capability,
                {},
            ).get("field", current.normalization_field)
            proof = requirement_service.prove_capability(
                service,
                capability,
                parser_id=current.parser_id,
                candidates=[field] if field else [],
            )
            if field is None or proof["field"] != field:
                return {
                    "ok": False,
                    "error": "requirement_replay_failed",
                    "capability": capability.semantic_capability,
                    "field": field,
                }
            cases.append({
                "capability": capability.semantic_capability,
                "field": field,
                "observations": [
                    requirement_service.proof_case(result)
                    for result in proof["observations"]
                ],
            })
        return {
            "ok": True,
            "readback": {
                "normalization_release": service.snapshot.version,
                "normalization_field": current.normalization_field,
                "capabilities": cases,
            },
        }

    parser_client = httpx.Client(
        timeout=3600,
        headers={"Authorization": f"Bearer {settings.bearer_token}"} if settings.bearer_token else {},
    )

    def default_parser_create(payload: dict) -> dict:
        try:
            runtime_run_id = payload.get("runtime_run_id")
            response = parser_client.post(
                f"{settings.parser_url.rstrip('/')}/v1/requirements",
                json=payload,
                headers={"X-Runtime-Run-Id": runtime_run_id} if isinstance(runtime_run_id, str) else None,
            )
            return response.json()
        except (httpx.HTTPError, ValueError) as error:
            return {"ok": False, "error": "requirement_research_failed", "exception_type": type(error).__name__}

    def default_parser_execute(requirement_id: str, expected_revision: int | None, runtime_run_id: str | None) -> dict:
        try:
            response = parser_client.post(
                f"{settings.parser_url.rstrip('/')}/v1/requirements/{requirement_id}/execute",
                json={"expected_revision": expected_revision},
                headers={"X-Runtime-Run-Id": runtime_run_id} if runtime_run_id else None,
            )
            return response.json()
        except (httpx.HTTPError, ValueError) as error:
            return {"ok": False, "error": "requirement_research_failed", "exception_type": type(error).__name__}

    @app.post("/v1/requirements", dependencies=[Depends(authorize)])
    def create_requirement(request: TransformationRequirementCreate, http_request: HttpRequest) -> dict:
        runtime_run_id = _runtime_run_id(http_request)
        if runtime_run_id is not None and request.runtime_run_id not in {None, runtime_run_id}:
            return {"ok": False, "error": "requirement_conflict"}
        requirement = TransformationRequirement(
            **request.model_dump(exclude={"runtime_run_id"}),
            runtime_run_id=runtime_run_id or request.runtime_run_id,
        )
        return _with_run_id(requirement_service.create_requirement(requirement), http_request)

    @app.get("/v1/requirements", dependencies=[Depends(authorize)])
    def list_requirements(
        status: str | None = None,
        runtime_run_id: str | None = None,
        parent_requirement_id: str | None = None,
        limit: int = 100,
    ) -> dict:
        items = requirement_service.list_requirements(
            status=status,
            runtime_run_id=runtime_run_id,
            parent_requirement_id=parent_requirement_id,
            limit=limit,
        )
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
        return requirement_service.execute_requirement(
            requirement_id,
            expected_revision=request.expected_revision,
            capability_resolver=capability_resolver or default_capability_resolver,
            parser_create=parser_requirement_create or default_parser_create,
            parser_execute=parser_requirement_execute or default_parser_execute,
            research_runner=transformation_research_runner or default_transformation_research,
            replay_runner=transformation_replay_runner or default_transformation_replay,
        )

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
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = Settings.from_env()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
