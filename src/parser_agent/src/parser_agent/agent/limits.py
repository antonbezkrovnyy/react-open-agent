import time

from parser_agent.config import Settings

def agent_limits() -> dict:
    settings = Settings.from_env(require_database=False)
    return {
        "max_model_calls": settings.agent_max_model_calls,
        "max_tool_calls": settings.agent_max_tool_calls,
        "deadline_seconds": settings.agent_deadline_seconds,
    }

def compaction_settings() -> dict:
    """Свёртка старых tool-результатов в model-запросе (механика — agent_core.compaction).

    Раунды, старше keep_rounds, уходят модели дайджестом; персистентная история
    и трасса остаются полными. Выключить — значение заведомо больше числа
    раундов прогона (например, 1000); env принимает только положительные.
    """
    settings = Settings.from_env(require_database=False)
    return {
        "keep_rounds": settings.agent_compact_keep_rounds,
        "preview_chars": settings.agent_compact_preview_chars,
    }


def check_agent_limits(budget_metrics: dict, tool_calls: int, started: float, limits: dict) -> None:
    if budget_metrics["model_calls"] > limits["max_model_calls"]:
        raise RuntimeError("agent_model_call_limit")
    if tool_calls > limits["max_tool_calls"]:
        raise RuntimeError("agent_tool_call_limit")
    if time.monotonic() - started > limits["deadline_seconds"]:
        raise RuntimeError("agent_deadline_exceeded")
