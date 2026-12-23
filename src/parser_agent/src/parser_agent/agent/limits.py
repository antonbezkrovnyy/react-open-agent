from parser_agent.config import Settings
from agent_core.limits import check_agent_limits as check_agent_limits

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
