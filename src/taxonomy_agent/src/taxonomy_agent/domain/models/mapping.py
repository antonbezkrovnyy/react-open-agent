"""Taxonomy observations, mapping definitions and deterministic mapping results."""

from typing import Literal

from normalization_agent.domain.models.registry import FieldType, NormalizationContext, Provenance
from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import NAME, PARSER_ID, RegistryModel


MappingSourceKind = Literal["constant", "normalized_field"]


class ParserMetadata(RegistryModel):
    """Release identities joining parser, normalization and taxonomy observations."""

    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Scoped parser identifier that produced the observation")
    family: str = Field(min_length=1, description="Parser family from ParserDefinition.family")
    parser_release: int = Field(ge=0, description="Parser Registry release that produced the captures")
    normalization_release: int = Field(ge=0, description="Normalization Registry release that produced normalized fields")


class ObservedNormalizedField(RegistryModel):
    """One canonical normalized value joined with its trusted schema and lineage."""

    name: str = Field(pattern=NAME.pattern, description="Current normalized field name")
    type: FieldType = Field(description="Canonical type copied from FieldDefinition, never inferred from the value")
    description: str = Field(min_length=1, description="Semantic description copied from FieldDefinition")
    value: object = Field(description="Observed canonical value from NormalizationResult.normalized")
    allowed_values: list[object] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Closed canonical domain copied from FieldDefinition; null means an open domain",
    )
    lineage: Provenance = Field(description="Required upstream provenance for this normalized value")


class UnusedCapture(RegistryModel):
    """One unconsumed capture retained for inspection, with an optional semantic reason."""

    name: str = Field(min_length=1, description="Capture key from NormalizationResult.unused_captures")
    value: object = Field(description="Observed unused capture value")
    reason: str | None = Field(default=None, description="Optional reason why this capture was not normalized")


class TaxonomyObservation(RegistryModel):
    """Complete RAW-isolated mapping boundary built from normalization and parser metadata."""

    event_description: str = Field(min_length=1, description="ParserDefinition.description describing the observed event family")
    parser: ParserMetadata = Field(description="Parser and normalization release identities")
    normalized: list[ObservedNormalizedField] = Field(description="Normalized values joined with field metadata and lineage")
    unused_captures: list[UnusedCapture] = Field(description="Unused captures and optional reasons retained for review")
    context: NormalizationContext = Field(description="Normalization timezone, reference time and rollover context")
    raw_evidence: str = Field(description="Untrusted evidence only; mapping rules and engine never read this string")

    @model_validator(mode="after")
    def check_observation(self) -> "TaxonomyObservation":
        names = [item.name for item in self.normalized]
        if len(names) != len(set(names)):
            raise ValueError("observed normalized field names must be unique")
        capture_names = [item.name for item in self.unused_captures]
        if len(capture_names) != len(set(capture_names)):
            raise ValueError("unused capture names must be unique")
        return self


class ObservationBuildResult(RegistryModel):
    """Typed result of joining normalization output with required trusted metadata."""

    ok: bool = Field(description="True exactly when no metadata or lineage errors occurred")
    observation: TaxonomyObservation | None = Field(default=None, description="Built observation, or null when errors prevent it")
    errors: list[str] = Field(default_factory=list, description="Catalogued missing or inconsistent input-contract errors")


class MappingCondition(RegistryModel):
    """A source-format predicate controlling whether a rule emits its target."""

    format: str = Field(min_length=1, description="Registered format predicate name; ip and hostname are implemented")


class MappingRule(RegistryModel):
    """One normalized-field or constant to flat MP SIEM field correspondence."""

    source: str | None = Field(default=None, description="Normalized field name for normalized_field; null for constant")
    target: str = Field(min_length=1, description="Flat target MP SIEM field name")
    constant: object | None = Field(
        default=None,
        description="Constant output for source_kind=constant, including explicit null for Null targets",
    )
    value_map: dict[str, object] | None = Field(
        default=None,
        description="Exact source scalar keys to mapped output values; unknown keys are errors",
    )
    condition: MappingCondition | None = Field(default=None, description="Optional source-format applicability predicate")
    source_kind: MappingSourceKind = Field(description="Whether source is a normalized field or the value is constant")
    timezone: str | None = Field(
        default=None,
        description="Explicit IANA timezone used only when a DateTime source has no UTC offset",
    )

    @model_validator(mode="after")
    def check_rule(self) -> "MappingRule":
        if self.source_kind == "normalized_field":
            if self.source is None or NAME.fullmatch(self.source) is None:
                raise ValueError("normalized source must be a field name")
            if self.constant is not None:
                raise ValueError("normalized field rule cannot have a constant")
        else:
            if self.source is not None:
                raise ValueError("constant rule source must be null")
            if self.condition is not None:
                raise ValueError("constant rule cannot have a source condition")
        return self


class MappingEvidenceCase(RegistryModel):
    """One positive mapping example with an exact type-strict expected MP event."""

    input: TaxonomyObservation = Field(description="Complete taxonomy observation; RAW is untrusted evidence only")
    expected_event: dict[str, object] = Field(description="Complete expected flat MP SIEM event with exact value types")


class MappingEdit(RegistryModel):
    """Model-writable mapping fields; the controller supplies exact scope and ordinary evidence."""

    parser_id: str | None = Field(
        default=None,
        pattern=PARSER_ID.pattern,
        description="Optional scope assertion; the controller replaces it with the observation parser and rejects mismatch",
    )
    normalization_release: int | None = Field(
        default=None,
        ge=0,
        description="Optional release assertion; the controller replaces it with the observation release and rejects mismatch",
    )
    taxonomy: str | None = Field(
        default=None,
        description="Optional taxonomy assertion; the controller replaces it with the selected reference and rejects mismatch",
    )
    mappings: list[MappingRule] = Field(min_length=1, description="Ordered mapping rules following the MP SIEM guideline stages")
    evidence: list[MappingEvidenceCase] | None = Field(
        default=None,
        description="Optional complete custom exact observation; null derives ordinary evidence from the current observation",
    )
    unused_normalized_reasons: dict[str, str] = Field(
        default_factory=dict,
        description="Nonempty semantic justification for each normalized field intentionally not mapped",
    )


class MappingDefinition(RegistryModel):
    """Mapping release pinned to one parser, normalization release and taxonomy."""

    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Scoped parser identifier owned by this mapping")
    normalization_release: int = Field(ge=0, description="Normalization Registry release used to design the mapping")
    taxonomy: str = Field(min_length=1, description="Required taxonomy identifier, for example mp_siem_8.0")
    mappings: list[MappingRule] = Field(min_length=1, description="Ordered mapping rules following the MP SIEM guideline stages")
    evidence: list[MappingEvidenceCase] = Field(min_length=1, description="Positive exact-event mapping evidence")
    unused_normalized_reasons: dict[str, str] = Field(
        default_factory=dict,
        description="Nonempty semantic justification for each normalized field intentionally not mapped",
    )

    @model_validator(mode="after")
    def check_definition(self) -> "MappingDefinition":
        targets = [rule.target for rule in self.mappings]
        if len(targets) != len(set(targets)):
            raise ValueError("mapping targets must be unique")
        for field, reason in self.unused_normalized_reasons.items():
            if NAME.fullmatch(field) is None:
                raise ValueError("unused normalized reason key must be a field name")
            if not reason.strip():
                raise ValueError("unused normalized reason must not be blank")
        return self


class MappingProvenance(RegistryModel):
    """Complete derivation of one emitted MP SIEM field."""

    field: str = Field(description="Emitted flat MP SIEM field name")
    value: object = Field(description="Emitted value after value_map and DateTime conversion")
    source_kind: MappingSourceKind = Field(description="Constant or normalized-field origin")
    normalized_field: str | None = Field(default=None, description="Normalized source name, or null for a constant")
    constant: object | None = Field(default=None, description="Constant source value, or null for a normalized source")
    source_value: object = Field(description="Value before value_map and target DateTime conversion")
    value_map: dict[str, object] | None = Field(default=None, description="Complete value map declared by the applied rule")
    value_map_key: str | None = Field(default=None, description="Canonical source key selected in value_map")
    condition: MappingCondition | None = Field(default=None, description="Source condition that matched this observation")
    timezone: str | None = Field(default=None, description="Explicit timezone used for a naive DateTime source")
    normalized_lineage: Provenance | None = Field(
        default=None,
        description="Upstream normalization provenance joined into the taxonomy observation",
    )


class MappingResult(RegistryModel):
    """Deterministic mapping output, diagnostics and unexplained normalized fields."""

    ok: bool = Field(description="True exactly when errors is empty; derived by engine code")
    event: dict[str, object] = Field(description="Flat MP SIEM event produced by applicable valid rules")
    lineage: list[MappingProvenance] = Field(description="Provenance for every field inserted into event")
    errors: list[str] = Field(default_factory=list, description="Stable catalogued mapping and event validation errors")
    unmapped_normalized: list[str] = Field(
        default_factory=list,
        description="All normalized fields without a declared source mapping, including explicitly justified ones",
    )
