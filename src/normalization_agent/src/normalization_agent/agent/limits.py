"""Бюджет цикла нормализации env-таблицей (зеркало agent/limits.py парсера).

Отказ бюджета — доменный код (agent_model_call_limit / agent_tool_call_limit /
agent_deadline_exceeded), а не зависание: частичный результат лучше зависшего.
"""
import time

from parser_agent.config import Settings


def positive_limit(name: str, default: int) -> int:
    return Settings.positive_int(name, default)


def agent_limits() -> dict:
    return {
        "max_model_calls": positive_limit("NORMALIZATION_AGENT_MAX_MODEL_CALLS", 40),
        "max_tool_calls": positive_limit("NORMALIZATION_AGENT_MAX_TOOL_CALLS", 80),
        "deadline_seconds": positive_limit("NORMALIZATION_AGENT_DEADLINE_SECONDS", 600),
    }


def compaction_settings() -> dict:
    """Свёртка старых tool-результатов в model-запросе (механика — agent_core.compaction).

    Раунды, старше keep_rounds, уходят модели дайджестом; персистентная история
    и трасса остаются полными. Выключить — значение заведомо больше числа
    раундов прогона (например, 1000); env принимает только положительные.
    """
    return {
        "keep_rounds": positive_limit("NORMALIZATION_AGENT_COMPACT_KEEP_ROUNDS", 6),
        "preview_chars": positive_limit("NORMALIZATION_AGENT_COMPACT_PREVIEW", 160),
    }


def check_agent_limits(budget_metrics: dict, tool_calls: int, started: float, limits: dict) -> None:
    if budget_metrics["model_calls"] > limits["max_model_calls"]:
        raise RuntimeError("agent_model_call_limit")
    if tool_calls > limits["max_tool_calls"]:
        raise RuntimeError("agent_tool_call_limit")
    if time.monotonic() - started > limits["deadline_seconds"]:
        raise RuntimeError("agent_deadline_exceeded")
