"""Taxonomy-specific env names; validation and budget enforcement live in agent_core."""

import os

from agent_core.limits import check_agent_limits as check_agent_limits
from agent_core.limits import positive_limit


def agent_limits() -> dict:
    return {
        "max_model_calls": positive_limit("TAXONOMY_AGENT_MAX_MODEL_CALLS", 160, os.getenv),
        "max_tool_calls": positive_limit("TAXONOMY_AGENT_MAX_TOOL_CALLS", 400, os.getenv),
        "deadline_seconds": positive_limit("TAXONOMY_AGENT_DEADLINE_SECONDS", 3600, os.getenv),
    }


def compaction_settings() -> dict:
    return {
        "keep_rounds": positive_limit("TAXONOMY_AGENT_COMPACT_KEEP_ROUNDS", 6, os.getenv),
        "preview_chars": positive_limit("TAXONOMY_AGENT_COMPACT_PREVIEW", 160, os.getenv),
    }
