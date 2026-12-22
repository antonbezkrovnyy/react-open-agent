"""Explicit model, tool and wall-clock budgets for taxonomy agent runs."""

import os
import time


def positive_limit(name: str, default: int) -> int:
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be a positive integer") from error
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def agent_limits() -> dict:
    return {
        "max_model_calls": positive_limit("TAXONOMY_AGENT_MAX_MODEL_CALLS", 160),
        "max_tool_calls": positive_limit("TAXONOMY_AGENT_MAX_TOOL_CALLS", 400),
        "deadline_seconds": positive_limit("TAXONOMY_AGENT_DEADLINE_SECONDS", 3600),
    }


def compaction_settings() -> dict:
    return {
        "keep_rounds": positive_limit("TAXONOMY_AGENT_COMPACT_KEEP_ROUNDS", 6),
        "preview_chars": positive_limit("TAXONOMY_AGENT_COMPACT_PREVIEW", 160),
    }


def check_agent_limits(metrics: dict, tool_calls: int, started: float, limits: dict) -> None:
    if metrics["model_calls"] > limits["max_model_calls"]:
        raise RuntimeError("agent_model_call_limit")
    if tool_calls > limits["max_tool_calls"]:
        raise RuntimeError("agent_tool_call_limit")
    if time.monotonic() - started > limits["deadline_seconds"]:
        raise RuntimeError("agent_deadline_exceeded")
