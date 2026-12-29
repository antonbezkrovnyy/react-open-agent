"""Composition root: one object holding all three deterministic engines + the SDK.

Imports of the three agent packages live ONLY here (see AGENTS.md). The taxonomy
MP runtime internally builds the normalization runtime, which owns the parser
runtime - so one constructor gives the whole stack on one database.
"""

from __future__ import annotations

from parser_agent.services.mp import cases as parser_mp_cases
from parser_agent.services.mp import runtime as parser_mp_runtime
from parser_agent.services.runtime import runtime as parser_registry_runtime
from taxonomy_agent.services.runtime import runtime_class_for_mode

from mp_authoring.config import settings


class MpAuthoringRuntime:
    """Owns the three deterministic engines; no LLM knowledge."""

    def __init__(self) -> None:
        self.taxonomy_service = runtime_class_for_mode("mp")(taxonomy=settings.taxonomy_reference)
        self.normalization_service = self.taxonomy_service.normalization_service
        self.parser_registry = parser_registry_runtime
        self.parser_cases = parser_mp_cases
        self.parser_dispatch = parser_mp_runtime

    @property
    def normalization_snapshot(self):
        return self.normalization_service.snapshot

    @property
    def parser_snapshot(self):
        return self.normalization_service.parser_snapshot

    def refresh_after_publish(self) -> None:
        """Re-read releases after this session published something."""
        self.normalization_service.refresh()
        self.taxonomy_service.refresh_normalization_release()
