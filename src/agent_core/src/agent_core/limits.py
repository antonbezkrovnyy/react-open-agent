"""Shared model/tool/wall-clock budget enforcement for bounded agent loops."""

from collections.abc import Callable
import time


def positive_limit(name: str, default: int, reader: Callable[[str], str | None]) -> int:
    """Read and validate one positive integer without giving core direct env access."""
    raw = reader(name)
    try:
        value = default if raw is None else int(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be a positive integer") from error
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def check_agent_limits(metrics: dict, tool_calls: int, started: float, limits: dict) -> None:
    if metrics["model_calls"] > limits["max_model_calls"]:
        raise RuntimeError("agent_model_call_limit")
    if tool_calls > limits["max_tool_calls"]:
        raise RuntimeError("agent_tool_call_limit")
    if time.monotonic() - started > limits["deadline_seconds"]:
        raise RuntimeError("agent_deadline_exceeded")


def limits_stop(metrics: dict, tool_calls: int, started: float, limits: dict) -> str | None:
    """Return the public budget code instead of raising through a completion controller."""
    try:
        check_agent_limits(metrics, tool_calls, started, limits)
    except RuntimeError as error:
        return str(error)
    return None
