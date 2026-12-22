"""Stable public errors for source and HTTP export failures."""

ERROR_CATALOG = {
    "logicore_export_api_unauthorized": "The request does not carry the configured API bearer credential.",
    "logicore_export_source_failed": "The owning XP formula source failed or returned an invalid contract.",
    "logicore_export_failed": "The export could not be assembled because of an internal conversion failure.",
}


class FormulaSourceError(RuntimeError):
    """An upstream transport or payload failure safe to expose as a stable code."""

    code = "logicore_export_source_failed"

    def __init__(self, exception_type: str) -> None:
        super().__init__(self.code)
        self.exception_type = exception_type


class ExportHttpError(RuntimeError):
    """HTTP failure with an allowlisted public payload."""

    def __init__(self, status_code: int, *, code: str, exception_type: str | None = None) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.detail = {
            "ok": False,
            "error": code,
            **({"exception_type": exception_type} if exception_type is not None else {}),
        }
