"""On-demand downloadable Logicore YAML and development conversion report."""

import hmac

from fastapi import Depends, FastAPI, Request, status
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import uvicorn

from logicore_export.config import Settings
from logicore_export.domain import LogicoreExport
from logicore_export.errors import ExportHttpError, FormulaSourceError, FormulaSourceModeError
from logicore_export.services import convert_formulas
from logicore_export.sources import FormulaSource, TaxonomyFormulaSource


def create_app(settings: Settings | None = None, *, source: FormulaSource | None = None) -> FastAPI:
    """Build an isolated API with an injectable read-only formula source."""
    settings = settings or Settings()
    formula_source = source or TaxonomyFormulaSource(
        settings.taxonomy_url,
        bearer_token=settings.upstream_bearer_token,
        timeout_seconds=settings.timeout_seconds,
    )
    bearer = HTTPBearer(auto_error=False)
    app = FastAPI(
        title="Logicore Normalization Export",
        version="1.0.0",
        description="Latest owned MP XP formulas to one downloadable Saturn normalization YAML.",
    )

    @app.exception_handler(ExportHttpError)
    async def export_error(_: Request, error: ExportHttpError) -> JSONResponse:
        return JSONResponse(status_code=error.status_code, content=error.detail)

    def authorize(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> None:
        expected = settings.bearer_token
        if expected and (
            credentials is None
            or credentials.scheme.lower() != "bearer"
            or not hmac.compare_digest(credentials.credentials, expected)
        ):
            raise ExportHttpError(status.HTTP_401_UNAUTHORIZED, code="logicore_export_api_unauthorized")

    def current_export() -> LogicoreExport:
        try:
            return convert_formulas(formula_source.latest_formulas())
        except FormulaSourceError as error:
            raise ExportHttpError(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                code="logicore_export_source_failed",
                exception_type=error.exception_type,
            ) from error
        except ExportHttpError:
            raise
        except Exception as error:
            raise ExportHttpError(
                status.HTTP_500_INTERNAL_SERVER_ERROR,
                code="logicore_export_failed",
                exception_type=type(error).__name__,
            ) from error

    @app.get("/health/live")
    def live() -> Response:
        """Report only process liveness without contacting the source or claiming MP support."""
        return JSONResponse(status_code=200, content={"ok": True, "status": "live"})

    @app.get("/health/ready")
    def ready() -> Response:
        """Report source support honestly without triggering conversion or formula downloads."""
        try:
            formula_source.check_readiness()
        except FormulaSourceModeError as error:
            return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content={
                "ok": False,
                "status": "unsupported",
                "error": "logicore_export_source_unsupported",
                "exception_type": error.exception_type,
            })
        except FormulaSourceError as error:
            return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content={
                "ok": False,
                "status": "unavailable",
                "error": "logicore_export_source_failed",
                "exception_type": error.exception_type,
            })
        return JSONResponse(status_code=200, content={"ok": True, "status": "ready"})

    @app.get("/v1/normalization.yml", dependencies=[Depends(authorize)])
    def download_normalization() -> Response:
        exported = current_export()
        return Response(
            content=exported.yaml.encode("utf-8"),
            media_type="application/yaml; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="normalization.yml"',
                "X-Source-Set-Sha256": exported.report.source_set_sha256,
            },
        )

    @app.get("/v1/results.json", dependencies=[Depends(authorize)])
    def download_results() -> JSONResponse:
        exported = current_export()
        return JSONResponse(
            content=exported.report.model_dump(mode="json"),
            headers={
                "Content-Disposition": 'attachment; filename="results.json"',
                "X-Source-Set-Sha256": exported.report.source_set_sha256,
            },
        )

    return app


def main() -> None:
    """Run the standalone HTTP service without any agent package imports."""
    settings = Settings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
