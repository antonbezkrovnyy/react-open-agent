"""Compatibility facade for Native and MP normalization runtime imports."""

from normalization_agent.services.native.runtime import (
    RuntimeNormalization,
    get_dream_artifact,
    get_dream_run,
    list_dream_artifacts,
    list_dream_runs,
    get_ingestion,
    list_ingestion,
)

__all__ = [
    "RuntimeNormalization",
    "get_dream_artifact",
    "get_dream_run",
    "list_dream_artifacts",
    "list_dream_runs",
    "get_ingestion",
    "list_ingestion",
]
