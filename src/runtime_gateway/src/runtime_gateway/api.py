"""One HTTP input for deterministic Parser → Normalization → Taxonomy execution."""

from contextlib import asynccontextmanager
import hmac
from typing import Literal

from fastapi import Depends, FastAPI, Request, status
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import httpx
from pydantic import BaseModel, ConfigDict, Field
import uvicorn

from .config import Settings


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
        description="Auto researches only a missing parser, profile or mapping through the owning agent's gates",
    )


class UpstreamError(Exception):
    """An HTTP or contract failure at one explicitly identified pipeline stage."""

    def __init__(self, status_code: int, detail: dict):
        super().__init__(str(detail.get("error", "upstream_failed")))
        self.status_code = status_code
        self.detail = detail


def create_app(settings: Settings | None = None, *, transport: httpx.BaseTransport | None = None) -> FastAPI:
    settings = settings or Settings()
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
        return JSONResponse(status_code=error.status_code, content=error.detail)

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

    def request(
        method: str,
        stage: str,
        base_url: str,
        path: str,
        payload: dict | None = None,
        timeout_seconds: float | None = None,
    ) -> dict:
        try:
            response = client.request(
                method,
                f"{base_url.rstrip('/')}{path}",
                json=payload,
                timeout=timeout_seconds or settings.timeout_seconds,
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
        try:
            body = response.json()
        except ValueError as error:
            raise UpstreamError(
                status.HTTP_502_BAD_GATEWAY,
                {"ok": False, "stage": stage, "error": "upstream_invalid_response"},
            ) from error
        if not isinstance(body, dict):
            raise UpstreamError(
                status.HTTP_502_BAD_GATEWAY,
                {"ok": False, "stage": stage, "error": "upstream_invalid_response"},
            )
        if response.is_error:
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
                    "upstream": body,
                },
            )
        return body

    def require_ok(stage: str, body: dict) -> None:
        if body.get("ok") is True:
            return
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

    def nested(stage: str, body: dict, key: str) -> dict:
        value = body.get(key)
        if not isinstance(value, dict):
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
        return {
            "stage": stage,
            "decision": decision,
            "case_id": body.get("case_id"),
            "research_id": body.get("research_id"),
            "active_release": body.get("active_release"),
            "open_feedback": body.get("open_feedback"),
        }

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
        return {"ok": True, "service": "runtime-gateway", "upstreams": reports}

    @app.post("/v1/process", dependencies=[Depends(authorize)])
    def process(input: ProcessRequest) -> dict:
        authoring_stages = []
        parsed = request(
            "POST",
            "parser",
            settings.parser_url,
            "/v1/parse",
            {"raw": input.raw, "parser_id": input.parser_id},
        )
        if parsed.get("ok") is not True and input.authoring == "auto" and has_error(parsed, "no_parser_matched"):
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
        if input.target == "event":
            normalization_input = {
                key: value
                for key, value in normalized.items()
                if key not in {"parser_release", "normalization_release"}
            }
            mapped = request(
                "POST",
                "taxonomy",
                settings.taxonomy_url,
                "/v1/map",
                {
                    "normalization": normalization_input,
                    "parser_release": parser_release,
                    "normalization_release": normalization_release,
                },
            )
            if (
                mapped.get("ok") is not True
                and input.authoring == "auto"
                and has_error(mapped, "taxonomy_mapping_not_found")
            ):
                researched = request(
                    "POST",
                    "taxonomy_authoring",
                    settings.taxonomy_url,
                    "/v1/research",
                    {
                        "normalization": normalization_input,
                        "parser_release": parser_release,
                        "normalization_release": normalization_release,
                        "context": normalized.get("context", input.context),
                    },
                    timeout_seconds=settings.authoring_timeout_seconds,
                )
                require_ok("taxonomy_authoring", researched)
                mapped = nested("taxonomy_authoring", researched, "mapping")
                authoring_stages.append(authoring_summary("taxonomy", researched))
            try:
                require_ok("taxonomy", mapped)
            except UpstreamError as error:
                error.detail["normalized"] = normalized.get("normalized", {})
                raise
            taxonomy_release = mapped.get("taxonomy_release")
            if not isinstance(taxonomy_release, int):
                raise UpstreamError(
                    status.HTTP_502_BAD_GATEWAY,
                    {"ok": False, "stage": "taxonomy", "error": "upstream_invalid_response", "details": mapped},
                )
            result["event"] = mapped.get("event", {})
            result["taxonomy"] = mapped.get("taxonomy")
            result["unmapped_normalized"] = mapped.get("unmapped_normalized", [])
            result["lineage"]["taxonomy"] = mapped.get("lineage", [])
            result["releases"]["taxonomy"] = taxonomy_release
        if input.include_trace:
            result["stages"] = {
                "parser": parsed,
                "normalization": normalized,
                **({"taxonomy": mapped} if mapped is not None else {}),
            }
        return result

    @app.get("/v1/config", dependencies=[Depends(authorize)])
    def runtime_config() -> dict:
        return {"ok": True, "settings": settings.public_dict()}

    return app


def main() -> None:
    settings = Settings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
