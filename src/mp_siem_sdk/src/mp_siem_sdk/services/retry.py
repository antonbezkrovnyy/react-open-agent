"""Bounded retry policy for transient official-process and sidecar-transport failures."""

RETRYABLE_PREFIXES = ("mp_sdk_process_failed:", "mp_sdk_timeout:")
PERMANENT_PROCESS_DETAILS = ("Unauthorized", "HTTP_400", "HTTP_401", "HTTP_403", "HTTP_404", "HTTP_422")


def is_retryable_code(code: str) -> bool:
    """Distinguish operational failures from permanent HTTP/authorization responses."""
    if any(code.endswith(f":{detail}") for detail in PERMANENT_PROCESS_DETAILS):
        return False
    return code.startswith(RETRYABLE_PREFIXES)


def is_retryable_report(report) -> bool:
    """Retry only operational failures, never formula, evidence or comparison verdicts."""
    if report.ok or not report.errors:
        return False
    return all(
        isinstance(code, str) and is_retryable_code(code)
        for code in report.errors
    )


def retry_delay(attempt: int, initial: float) -> float:
    """Return the exponential delay before the next one-based attempt."""
    return initial * (2 ** max(0, attempt - 1))
