"""Normalization agent budgets from typed Settings; enforcement lives in agent_core."""

from agent_core.limits import check_agent_limits as check_agent_limits
from normalization_agent.config import Settings


def agent_limits() -> dict:
    settings = Settings.from_env(require_database=False)
    return {
        "max_model_calls": settings.agent_max_model_calls,
        "max_tool_calls": settings.agent_max_tool_calls,
        "deadline_seconds": settings.agent_deadline_seconds,
    }


def compaction_settings() -> dict:
    """Compaction folds only model requests; persistent history and traces stay complete."""
    settings = Settings.from_env(require_database=False)
    return {
        "keep_rounds": settings.agent_compact_keep_rounds,
        "preview_chars": settings.agent_compact_preview_chars,
    }
