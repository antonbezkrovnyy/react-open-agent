"""Normalization-specific env names; validation and budget enforcement live in agent_core."""

from agent_core.limits import check_agent_limits as check_agent_limits
from agent_core.limits import positive_limit
from parser_agent.config import Settings


def agent_limits() -> dict:
    return {
        "max_model_calls": positive_limit("NORMALIZATION_AGENT_MAX_MODEL_CALLS", 40, Settings.config_value),
        "max_tool_calls": positive_limit("NORMALIZATION_AGENT_MAX_TOOL_CALLS", 80, Settings.config_value),
        "deadline_seconds": positive_limit("NORMALIZATION_AGENT_DEADLINE_SECONDS", 600, Settings.config_value),
    }


def compaction_settings() -> dict:
    """Compaction folds only model requests; persistent history and traces stay complete."""
    return {
        "keep_rounds": positive_limit("NORMALIZATION_AGENT_COMPACT_KEEP_ROUNDS", 6, Settings.config_value),
        "preview_chars": positive_limit("NORMALIZATION_AGENT_COMPACT_PREVIEW", 160, Settings.config_value),
    }
