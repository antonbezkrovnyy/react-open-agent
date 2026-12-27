"""Shared model/tool/wall-clock budget enforcement for bounded agent loops."""

from collections.abc import Callable
import time
from typing import TypedDict


class AgentMetrics(TypedDict, total=False):
    """Model-call counter consumed by the shared budget guard."""

    model_calls: int


class AgentLimits(TypedDict):
    """Positive model, tool and wall-clock limits for one agent run."""

    max_model_calls: int
    max_tool_calls: int
    deadline_seconds: int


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


def check_agent_limits(metrics: AgentMetrics, tool_calls: int, started: float, limits: AgentLimits) -> None:
    if metrics["model_calls"] > limits["max_model_calls"]:
        raise RuntimeError("agent_model_call_limit")
    if tool_calls > limits["max_tool_calls"]:
        raise RuntimeError("agent_tool_call_limit")
    if time.monotonic() - started > limits["deadline_seconds"]:
        raise RuntimeError("agent_deadline_exceeded")


def limits_stop(metrics: AgentMetrics, tool_calls: int, started: float, limits: AgentLimits) -> str | None:
    """Return the public budget code instead of raising through a completion controller."""
    try:
        check_agent_limits(metrics, tool_calls, started, limits)
    except RuntimeError as error:
        return str(error)
    return None
