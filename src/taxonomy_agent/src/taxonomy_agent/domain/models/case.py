"""Taxonomy observation cases whose verdicts are derived from mapping facts."""

from typing import Literal

from normalization_agent.domain.models.registry import NormalizationContext
from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import PARSER_ID, RegistryModel
from taxonomy_agent.domain.models.coordinated import CoordinatedEventPayload
from taxonomy_agent.domain.models.mapping import MappingResult


TaxonomyVerdict = Literal["reuse", "extend", "new_mapping", "blocked"]


class CaseResult(RegistryModel):
    """Code-assembled outcome of one normalized-event taxonomy investigation."""

    verdict: TaxonomyVerdict = Field(description="Closed verdict derived from the base and candidate mappings")
    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Scoped parser that produced the observation")
    parser_release: int = Field(ge=0, description="Parser Registry release identity of the observation")
    normalization_release: int = Field(ge=0, description="Normalization Registry release identity of the mapping")
    base_release: int = Field(ge=0, description="Taxonomy release from which the investigation started")
    draft_id: str | None = Field(default=None, description="Controller-saved draft, attached after submission when changed")
    state_hash: str = Field(description="Content hash of the exact candidate used to derive this result")
    reason: str = Field(min_length=1, description="Evidence-based explanation supplied through CaseForm")
    limitations: list[str] = Field(default_factory=list, description="Specific unresolved semantic or evidence limitations")
    unused_normalized_reasons: dict[str, str] = Field(
        default_factory=dict,
        description="Reason for every normalized field intentionally absent from mapping sources",
    )
    mapping: MappingResult | None = Field(default=None, description="Deterministic preview of the submitted candidate")
    blocking_feedback_ids: list[int] = Field(default_factory=list, description="Open blocking capability feedback for a blocked result")


class CaseForm(RegistryModel):
    """Model-writable case slots; deliberately has no verdict field."""

    draft_id: str | None = Field(default=None, description="Optional existing controller-created draft identity")
    reason: str | None = Field(default=None, description="Evidence-based reason for the code-derived verdict")
    limitations: str | None = Field(default=None, description="Unresolved limitations; required for a blocked submission")
    unused_normalized_reasons: dict[str, str] | None = Field(
        default=None,
        description="Nonempty reasons keyed by intentionally unused normalized field",
    )
    coordinated_event: CoordinatedEventPayload | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Optional neutral RuBackup event required before submitting a coordinated parser case",
    )
    mp_formula: str | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Optional formula.xp for official SDK validation; RuBackup coordinated submit requires it, ordinary cases may also store it",
    )
    submitted_result: CaseResult | None = Field(default=None, description="Code-assembled result present only after submission")


class ObservationCase(RegistryModel):
    """Persistent taxonomy investigation tied to immutable parser and release identities."""

    case_id: str = Field(min_length=1, description="Stable identifier assigned by the case service")
    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Scoped parser under investigation")
    raw: str = Field(min_length=1, description="Original untrusted event evidence retained for reproduction")
    context: NormalizationContext = Field(default_factory=NormalizationContext, description="Normalization context used to build the observation")
    base_release: int = Field(ge=0, description="Taxonomy release at case creation")
    parser_release: int = Field(ge=0, description="Parser Registry release at case creation")
    normalization_release: int = Field(ge=0, description="Normalization Registry release at case creation")
    status: Literal["open", "submitted", "stale"] = Field(default="open", description="Persistence phase controlled by case code")
    research_id: int | None = Field(default=None, description="Per-run research record linked to this case")
    form: CaseForm = Field(default_factory=CaseForm, description="Writable form slots and the code-assembled submitted result")

    @model_validator(mode="after")
    def check_submission_shape(self) -> "ObservationCase":
        if self.status == "submitted" and self.form.submitted_result is None:
            raise ValueError("submitted case requires result")
        if self.status != "submitted" and self.form.submitted_result is not None:
            raise ValueError("result requires submitted status")
        return self
