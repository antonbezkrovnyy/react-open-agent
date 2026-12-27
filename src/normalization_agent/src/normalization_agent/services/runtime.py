"""Neutral runtime facade: shared storage helpers, mode selection, compat exports."""

from normalization_agent.services.native.runtime import (
    RuntimeNormalization,
    NormalizationRuntimeBase,
    get_dream_artifact,
    get_dream_run,
    list_dream_artifacts,
    list_dream_runs,
    get_ingestion,
    list_ingestion,
)


def runtime_class_for_mode(mode: str | None = None) -> type[NormalizationRuntimeBase]:
    """One process runs one mode; resolve the runtime class from NORMALIZATION_MODE.

    The MP import is lazy: a Native process must not load the MP SDK through
    this selector.
    """
    from normalization_agent.config import Settings

    selected = mode or Settings.from_env().mode
    if selected == "mp":
        from normalization_agent.services.mp.runtime import RuntimeMpNormalization
        return RuntimeMpNormalization
    return RuntimeNormalization


__all__ = [
    "RuntimeNormalization",
    "NormalizationRuntimeBase",
    "runtime_class_for_mode",
    "get_dream_artifact",
    "get_dream_run",
    "list_dream_artifacts",
    "list_dream_runs",
    "get_ingestion",
    "list_ingestion",
]
