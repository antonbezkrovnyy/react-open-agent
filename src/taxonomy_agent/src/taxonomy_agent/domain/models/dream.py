"""Typed deterministic candidates produced by Taxonomy Registry maintenance review."""

from typing import Literal

from pydantic import Field

from parser_agent.domain.models.primitives import RegistryModel


class TaxonomyDreamCandidate(RegistryModel):
    """One evidence-linked maintenance candidate; review never applies it directly."""

    kind: Literal["stale_normalization_release", "duplicate_mapping"] = Field(
        description="Closed maintenance candidate category derived from registry content",
    )
    parser_ids: list[str] = Field(min_length=1, description="Parser identities owning the affected mappings")
    summary: str = Field(min_length=1, description="Concrete observed registry condition")
    action: str = Field(min_length=1, description="Safe next action through the ordinary publication gates")
    normalization_release: int = Field(ge=0, description="Pinned release found in the affected mapping")
    current_normalization_release: int = Field(ge=0, description="Actual active Normalization release")
