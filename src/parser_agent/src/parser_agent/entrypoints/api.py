"""Standalone HTTP API backed by the persistent parser ingestion outbox."""

from collections.abc import Callable
from contextlib import asynccontextmanager
import hmac
import threading

from fastapi import Depends, FastAPI, HTTPException, Request as HttpRequest, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
import uvicorn

from parser_agent.agent.cli import make_agent
from parser_agent.agent.modes import StandaloneTargetMode
from parser_agent.agent.observation import run_observation
from parser_agent.config import Settings
from parser_agent.domain.models.requirements import ExtractionContract, ExtractionGolden, ExtractionRequirement
from parser_agent.entrypoints import ingest, trace_analysis
from parser_agent.services import requirements as requirement_service
from parser_agent.services.authoring import authoring
from parser_agent.services.runtime import runtime


class ObservationRequest(BaseModel):
    """One RAW observation submitted to the process-selected parser target."""

    model_config = ConfigDict(extra="forbid")

    raw: str = Field(min_length=1, description="One raw log line or event for parser research/replay")


class ParseRequest(ObservationRequest):
    """One synchronous deterministic execution against the active parser release."""

    parser_id: str | None = Field(
        default=None,
        min_length=1,
        description="Optional exact parser; without it global dispatch selects exactly one match",
    )
    formula_sha256: str | None = Field(
        default=None,
        pattern=r"^[0-9a-f]{64}$",
        description="Optional exact MP formula revision; without it newest working revisions are replayed",
    )


class BatchParseRequest(BaseModel):
    """Up to 100 RAW observations replayed through the official MP batch runtime."""

    model_config = ConfigDict(extra="forbid")

    raws: list[str] = Field(min_length=1, max_length=100, description="Ordered RAW inputs; results preserve their order")


class ResearchRequest(ObservationRequest):
    """One unknown RAW explicitly submitted for bounded LLM research and gated publication."""

    diagnosis: dict | None = Field(
        default=None,
        description="Optional deterministic no-match diagnosis from the preceding parse attempt",
    )


class ExtractionRequirementCreate(BaseModel):
    """Trusted Normalization input for one parser-owned extraction requirement."""

    model_config = ConfigDict(extra="forbid")

    parent_requirement_id: str | None = Field(default=None, description="Normalization transformation identity")
    causation_ids: list[str] = Field(default_factory=list, description="Ordered root and intermediate requirement IDs")
    runtime_run_id: str | None = Field(default=None, min_length=32, max_length=32, description="External runtime run")
    parser_id: str = Field(description="Parser that must provide the missing capture")
    field: str = Field(description="Required capture selected by Normalization")
    expected_contract: ExtractionContract = Field(description="Type and constraints of the required capture")
    evidence: list[str] = Field(min_length=1, description="RAW observations proving the requirement")
    golden_tests: list[ExtractionGolden] = Field(min_length=1, description="Exact replay cases required for closing")
    blocking: bool = Field(default=True, description="Whether upstream work must wait for this capture")
    base_parser_release: int = Field(ge=0, description="Parser release on which the capture was missing")


class RequirementExecuteRequest(BaseModel):
    """Optimistic-concurrency guard for a synchronous requirement resume."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int | None = Field(
        default=None, ge=0, description="Exact requirement revision expected by the caller"
    )


def _public_record(record: dict) -> dict:
    return {key: value for key, value in record.items() if key not in {"raw", "trace_path"}}


def _public_trace(trace: dict) -> dict:
    return {key: value for key, value in trace.items() if key != "path"}


def _runtime_run_id(request: HttpRequest | None) -> str | None:
    if request is None:
        return None
    value = request.headers.get("x-runtime-run-id", "")
    return value if len(value) == 32 and all(char in "0123456789abcdef" for char in value) else None


def _with_run_id(payload: dict, request: HttpRequest) -> dict:
    runtime_run_id = _runtime_run_id(request)
    return {**payload, **({"runtime_run_id": runtime_run_id} if runtime_run_id is not None else {})}


class IngestionWorker:
    """Explicit in-process worker; multiple replicas are serialized by the DB lock."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.target_mode: StandaloneTargetMode = settings.require_target_mode()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._agent = None
        self.last_error: str | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name=f"parser-ingestion-{self.target_mode}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=min(self.settings.ingestion_interval_seconds, 5))

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                ingest.recover_stale(self.settings.ingestion_stale_after_seconds)
                if self._agent is None:
                    self._agent = make_agent(self.target_mode)
                report = ingest.process_pending(
                    self.settings.ingestion_batch_limit,
                    agent=self._agent,
                    target_mode=self.target_mode,
                )
                self.last_error = None if report["ok"] else "ingestion_contains_failed_records"
            except Exception as error:
                self.last_error = f"{type(error).__name__}: {error}"
            self._stop.wait(self.settings.ingestion_interval_seconds)


def create_app(
    settings: Settings | None = None,
    *,
    worker_enabled: bool | None = None,
    research_runner: Callable | None = None,
    agent_factory: Callable | None = None,
    extraction_research_runner: Callable | None = None,
    extraction_replay_runner: Callable | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    target_mode = settings.require_target_mode()
    use_worker = settings.api_worker_enabled if worker_enabled is None else worker_enabled
    worker = IngestionWorker(settings) if use_worker else None
    bearer = HTTPBearer(auto_error=False)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        runtime.ensure_schema()
        if worker is not None:
            worker.start()
        try:
            yield
        finally:
            if worker is not None:
                worker.stop()

    app = FastAPI(
        title="Parser Agent API",
        version="1.0.0",
        lifespan=lifespan,
        description=f"Standalone Parser Agent running in explicit {target_mode} mode.",
    )

    @app.middleware("http")
    async def propagate_runtime_run_id(request: HttpRequest, call_next):
        response = await call_next(request)
        runtime_run_id = _runtime_run_id(request)
        if runtime_run_id is not None:
            response.headers["X-Runtime-Run-Id"] = runtime_run_id
        return response

    def authorize(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> None:
        expected = settings.api_bearer_token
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
        return {"ok": True, "service": "parser-agent", "target_mode": target_mode}

    @app.get("/health/ready")
    def ready() -> dict:
        try:
            if target_mode == "mp":
                from parser_agent.services.mp import cases as mp_cases

                registry = {"validated_formulas": len(mp_cases.validated_candidates())}
            else:
                registry = runtime.counts()
        except Exception as error:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"error": "database_not_ready", "exception_type": type(error).__name__},
            ) from error
        return {
            "ok": True,
            "target_mode": target_mode,
            "registry": registry,
            "worker": {
                "enabled": worker is not None,
                "running": worker.running if worker is not None else False,
                "last_error": worker.last_error if worker is not None else None,
            },
        }

    @app.post("/v1/parse", dependencies=[Depends(authorize)])
    def parse_observation(request: ParseRequest, http_request: HttpRequest) -> dict:
        if len(request.raw) > settings.max_raw_chars:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail={"error": "resource_limit:max_raw_chars", "max_raw_chars": settings.max_raw_chars},
            )
        if target_mode == "mp":
            from parser_agent.services.mp import runtime as mp_runtime

            executed = mp_runtime.execute_observation(request.raw, formula_sha256=request.formula_sha256)
            if request.parser_id is not None and (
                not executed.get("ok") or executed.get("parser_id") != request.parser_id
            ):
                return _with_run_id({
                    "ok": False,
                    "error": "parser_not_found",
                    "parser_id": request.parser_id,
                    "dispatch": executed,
                }, http_request)
            return _with_run_id(executed, http_request)
        return _with_run_id(runtime.parse(request.raw, request.parser_id), http_request)

    @app.post("/v1/parse/batch", dependencies=[Depends(authorize)])
    def parse_batch(request: BatchParseRequest, http_request: HttpRequest) -> dict:
        if target_mode != "mp":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"error": "native_only_operation", "operation": "batch_parse"},
            )
        too_long = next((len(raw) for raw in request.raws if len(raw) > settings.max_raw_chars), None)
        if too_long is not None:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail={"error": "resource_limit:max_raw_chars", "max_raw_chars": settings.max_raw_chars},
            )
        from parser_agent.services.mp import runtime as mp_runtime

        return _with_run_id({
            "ok": True,
            "target_mode": "mp",
            "items": mp_runtime.execute_observations(request.raws),
        }, http_request)
    @app.get("/v1/formulas/{formula_sha256}", dependencies=[Depends(authorize)])
    def get_formula(formula_sha256: str, parser_id: str) -> dict:
        if target_mode != "mp":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"error": "mp_only_operation", "operation": "parser_formula_read"},
            )
        from parser_agent.services.mp import cases as mp_cases

        candidate = mp_cases.validated_formula(formula_sha256, parser_id)
        if candidate is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "case_not_found", "parser_id": parser_id, "formula_sha256": formula_sha256},
            )
        return {"ok": True, **candidate}

    @app.post("/v1/research", dependencies=[Depends(authorize)])
    def research_observation(request: ResearchRequest, http_request: HttpRequest) -> dict:
        if len(request.raw) > settings.max_raw_chars:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail={"error": "resource_limit:max_raw_chars", "max_raw_chars": settings.max_raw_chars},
            )
        if target_mode == "mp":
            from parser_agent.services.mp.authoring import mp_authoring

            result = mp_authoring.research(
                raw=request.raw,
                target_mode=target_mode,
                trace_dir=settings.ingestion_trace_dir,
                runner=research_runner or run_observation,
                agent_factory=agent_factory or make_agent,
                runtime_run_id=_runtime_run_id(http_request),
            )
        else:
            result = authoring.research(
                raw=request.raw,
                target_mode=target_mode,
                trace_dir=settings.ingestion_trace_dir,
                runner=research_runner or run_observation,
                agent_factory=agent_factory or make_agent,
                diagnosis=request.diagnosis,
                runtime_run_id=_runtime_run_id(http_request),
            )
        return _with_run_id(result, http_request) if result.get("ok") else result

    def default_extraction_research(current: ExtractionRequirement, checkpoint: Callable[[dict], None]) -> dict:
        return authoring.research_requirement(
            current,
            checkpoint,
            target_mode=target_mode,
            trace_dir=settings.ingestion_trace_dir,
            runner=research_runner or run_observation,
            agent_factory=agent_factory or make_agent,
        )

    def default_extraction_replay(current: ExtractionRequirement, parser_release: int) -> dict:
        return runtime.replay_extraction_requirement(current, parser_release)

    def require_native_requirements() -> None:
        if target_mode == "mp":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"error": "native_only_operation", "operation": "extraction_requirements"},
            )

    @app.post("/v1/requirements", dependencies=[Depends(authorize)])
    def create_requirement(request: ExtractionRequirementCreate, http_request: HttpRequest) -> dict:
        require_native_requirements()
        runtime_run_id = _runtime_run_id(http_request)
        if runtime_run_id is not None and request.runtime_run_id not in {None, runtime_run_id}:
            return {"ok": False, "error": "requirement_conflict"}
        requirement = ExtractionRequirement(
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
        require_native_requirements()
        items = requirement_service.list_requirements(
            status=status,
            runtime_run_id=runtime_run_id,
            parent_requirement_id=parent_requirement_id,
            limit=limit,
        )
        return {"ok": True, "items": items, "total": len(items)}

    @app.get("/v1/requirements/{requirement_id}", dependencies=[Depends(authorize)])
    def get_requirement(requirement_id: str) -> dict:
        require_native_requirements()
        item = requirement_service.get_requirement(requirement_id)
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "requirement_not_found", "requirement_id": requirement_id},
            )
        return {"ok": True, "requirement": item}

    @app.post("/v1/requirements/{requirement_id}/execute", dependencies=[Depends(authorize)])
    def execute_requirement(requirement_id: str, request: RequirementExecuteRequest) -> dict:
        require_native_requirements()
        return requirement_service.execute_requirement(
            requirement_id,
            expected_revision=request.expected_revision,
            research_runner=extraction_research_runner or default_extraction_research,
            replay_runner=extraction_replay_runner or default_extraction_replay,
        )

    @app.post("/v1/observations", dependencies=[Depends(authorize)])
    def submit_observation(request: ObservationRequest) -> dict:
        if len(request.raw) > settings.max_raw_chars:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail={"error": "resource_limit:max_raw_chars", "max_raw_chars": settings.max_raw_chars},
            )
        try:
            record = ingest.enqueue_raw(request.raw, target_mode=target_mode)
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={"error": str(error)},
            ) from error
        except RuntimeError as error:
            if str(error) != "ingestion_backpressure":
                raise
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={"error": "ingestion_backpressure"},
            ) from error
        return {"ok": True, "target_mode": target_mode, "observation": _public_record(record)}

    @app.get("/v1/observations/{ingestion_id}", dependencies=[Depends(authorize)])
    def observation_status(ingestion_id: str) -> dict:
        record = runtime.get_ingestion(ingestion_id)
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "ingestion_not_found", "ingestion_id": ingestion_id},
            )
        return {"ok": True, "observation": _public_record(record)}

    @app.get("/v1/traces", dependencies=[Depends(authorize)])
    def list_traces(status: str | None = None, runtime_run_id: str | None = None, limit: int = 50) -> dict:
        items = runtime.list_observation_traces(
            include_content=False,
            runtime_run_id=runtime_run_id,
            limit=max(1, min(limit, 100)),
        )
        if status is not None:
            items = [item for item in items if item["status"] == status]
        items = [_public_trace(item) for item in items]
        return {"ok": True, "items": items, "total": len(items)}

    @app.get("/v1/traces/{trace_id}", dependencies=[Depends(authorize)])
    def get_trace(trace_id: str) -> dict:
        item = runtime.get_observation_trace(trace_id)
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "observation_trace_not_found", "trace_id": trace_id},
            )
        return {"ok": True, "trace": _public_trace(item)}

    @app.get("/v1/feedback", dependencies=[Depends(authorize)])
    def feedback(status: str = "open", inbox: bool = False) -> dict:
        items = runtime.list_feedback(status=status, agent="parser", inbox=inbox)
        return {"ok": True, "items": items, "total": len(items)}

    @app.post("/v1/analysis/run", dependencies=[Depends(authorize)])
    def run_analysis(http_request: HttpRequest, force: bool = False) -> dict:
        return trace_analysis.maybe_run(force=force, runtime_run_id=_runtime_run_id(http_request))

    @app.get("/v1/analysis/runs", dependencies=[Depends(authorize)])
    def analysis_runs(status: str | None = None, runtime_run_id: str | None = None, limit: int = 50) -> dict:
        items = runtime.list_analysis_runs(
            status=status,
            runtime_run_id=runtime_run_id,
            limit=max(1, min(limit, 100)),
        )
        return {"ok": True, "items": items, "total": len(items)}

    @app.get("/v1/analysis/runs/{analysis_id}", dependencies=[Depends(authorize)])
    def analysis_run(analysis_id: str) -> dict:
        item = runtime.get_analysis_run(analysis_id)
        if item is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error": "analysis_run_not_found", "analysis_id": analysis_id},
            )
        return {"ok": True, "analysis": item}

    @app.get("/v1/analysis/findings", dependencies=[Depends(authorize)])
    def analysis_findings(analysis_id: str = "", limit: int = 100) -> dict:
        items = runtime.list_analysis_findings(analysis_id=analysis_id, limit=max(1, min(limit, 500)))
        return {"ok": True, "items": items, "total": len(items)}

    @app.get("/v1/registry/summary", dependencies=[Depends(authorize)])
    def registry_summary() -> dict:
        if target_mode == "mp":
            from parser_agent.services.mp import cases as mp_cases

            return {
                "ok": True,
                "target_mode": target_mode,
                "validated_formulas": len(mp_cases.validated_candidates()),
                "open_feedback": len(runtime.list_feedback("open", agent="parser")),
            }
        return {"ok": True, "target_mode": target_mode, **runtime.counts()}

    @app.get("/v1/config", dependencies=[Depends(authorize)])
    def runtime_config() -> dict:
        return {"ok": True, "settings": settings.public_dict()}

    return app


def main() -> None:
    settings = Settings.from_env()
    settings.require_target_mode()
    uvicorn.run(
        create_app(settings),
        host=settings.api_host,
        port=settings.api_port,
    )


if __name__ == "__main__":
    main()

