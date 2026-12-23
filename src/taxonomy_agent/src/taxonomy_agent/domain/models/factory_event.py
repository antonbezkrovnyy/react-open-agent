"""Complete frontend-shaped Factory event search results."""

from typing import Literal
from uuid import UUID

from pydantic import Field

from parser_agent.domain.models.primitives import RegistryModel
from taxonomy_agent.domain.models.factory import FactoryResult, NonBlank


class FactoryEventSearchResult(RegistryModel):
    """Complete events or an explicit coverage failure without partial event payloads."""

    ok: bool = Field(description="True only for a complete ready result or a proven empty Core search")
    status: Literal[
        "ready",
        "empty",
        "materialization_required",
        "materialization_incomplete",
        "stale",
        "materialization_failed",
    ] = Field(description="Complete coverage outcome shared by every returned event")
    tenant_id: UUID | NonBlank = Field(description="Tenant predicate applied to Core, archive and every projection")
    events: list[FactoryResult] = Field(
        default_factory=list,
        description="Complete core, applied_modules, lineage and exact releases; never a partial event",
    )
    materialized: bool = Field(default=False, description="Whether any projection was synchronously materialized")
    missing_modules: list[str] = Field(
        default_factory=list,
        description="Modules whose exact ready projection coverage prevented a complete event response",
    )
    errors: list[str] = Field(default_factory=list, description="Sanitized catalogued coverage or search errors")
    limit: int = Field(ge=1, le=100, description="Maximum number of complete events requested")
    offset: int = Field(ge=0, description="Number of Core rows skipped before event assembly")
    has_more: bool = Field(description="Whether another Core row exists beyond this page")
    next_offset: int | None = Field(default=None, ge=0, description="Offset for the next page when has_more is true")
