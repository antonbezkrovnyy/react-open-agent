import os
import time


def positive_limit(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value < 1:
        raise ValueError(f"{name} must be positive")
    return value

def agent_limits() -> dict:
    return {
        "max_model_calls": positive_limit("PARSER_AGENT_MAX_MODEL_CALLS", 40),
        "max_tool_calls": positive_limit("PARSER_AGENT_MAX_TOOL_CALLS", 80),
        "deadline_seconds": positive_limit("PARSER_AGENT_DEADLINE_SECONDS", 600),
    }

def check_agent_limits(budget_metrics: dict, tool_calls: int, started: float, limits: dict) -> None:
    if budget_metrics["model_calls"] > limits["max_model_calls"]:
        raise RuntimeError("agent_model_call_limit")
    if tool_calls > limits["max_tool_calls"]:
        raise RuntimeError("agent_tool_call_limit")
    if time.monotonic() - started > limits["deadline_seconds"]:
        raise RuntimeError("agent_deadline_exceeded")
