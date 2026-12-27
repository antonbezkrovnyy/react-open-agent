"""Native Registry runtime: mode bindings over the shared normalization base."""

from normalization_agent.services.runtime_base import (
    NormalizationRuntimeBase,
    get_dream_artifact,
    get_dream_run,
    list_dream_artifacts,
    list_dream_runs,
    get_ingestion,
    list_ingestion,
)

__all__ = [
    "RuntimeNormalization",
    "NormalizationRuntimeBase",
    "get_dream_artifact",
    "get_dream_run",
    "list_dream_artifacts",
    "list_dream_runs",
    "get_ingestion",
    "list_ingestion",
]


class RuntimeNormalization(NormalizationRuntimeBase):
    """Native Registry runtime.

    MP compositions are never executed here: ``formula_executor`` stays ``None``
    and the engine answers ``mp_formula_executor_required`` if an MP profile
    ever reaches a Native process.
    """

    formula_executor = None

    def _case_service(self):
        from normalization_agent.services import cases as case_service

        return case_service
