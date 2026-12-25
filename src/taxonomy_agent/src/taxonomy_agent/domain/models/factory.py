"""Native Factory Core, versioned dictionaries and declarative module contracts."""

from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

from normalization_agent.domain.models.registry import FieldType, NormalizationResult, Provenance
from pydantic import AwareDatetime, Field, StringConstraints, model_validator

from parser_agent.domain.models.primitives import NAME, PARSER_ID, RegistryModel, canonical_hash
from taxonomy_agent.domain.models.mapping import TaxonomyObservation


NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
RegistryName = Annotated[str, StringConstraints(pattern=NAME.pattern)]
ParserId = Annotated[str, StringConstraints(pattern=PARSER_ID.pattern)]
FactorySeverity = Literal["debug", "info", "warning", "error", "critical"]
FactoryTransform = Literal["lowercase", "strip_trailing_dot"]
FACTORY_CORE_SCHEMA_VERSION = 2
FACTORY_ORIGIN_MODULE = "origin_v1"
FACTORY_ARCHIVE_SCHEMA_VERSION = 1


class FactoryCore(RegistryModel):
    """Stable flat Factory event Core; every subject-matter attribute lives in modules."""

    record_id: UUID = Field(description="Unique log-manager record identifier")
    tenant_id: UUID | NonBlank = Field(description="Tenant ownership and access-boundary identifier")
    schema_version: Literal[1, 2] = Field(description="Factory Core contract version; 1 is accepted only for legacy archives")
    received_timestamp: AwareDatetime = Field(description="UTC timestamp when the log manager accepted the record")
    raw_reference: NonBlank = Field(description="Reference to the immutable original representation, never its parsed content")
    event_timestamp: AwareDatetime | None = Field(
        default=None,
        description="Proven UTC event occurrence time, or null when not observed",
    )
    event_type: list[NonBlank] = Field(
        default_factory=list,
        description="Sorted unique semantic event-type dictionary values; empty means no type was proven",
    )
    event_modules: list[RegistryName] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Exact applied module names matching applied_modules; null only in legacy Core v1 archives",
    )
    event_severity: FactorySeverity | None = Field(
        default=None,
        description="Proven closed severity value, or null when not observed",
    )
    message: str | None = Field(default=None, description="Proven searchable event message, or null when absent")

    @model_validator(mode="after")
    def check_core(self) -> "FactoryCore":
        for name, value in (("received_timestamp", self.received_timestamp), ("event_timestamp", self.event_timestamp)):
            if value is not None and value.utcoffset() != timedelta(0):
                raise ValueError(f"invalid_datetime_utc:{name}:{value.isoformat()}")
        if self.event_type != sorted(set(self.event_type)):
            raise ValueError("factory_event_type_set_invalid")
        if self.event_modules is not None and self.event_modules != sorted(set(self.event_modules)):
            raise ValueError("factory_event_modules_set_invalid")
        return self


class FactoryRecordMetadata(RegistryModel):
    """Immutable log-manager identity required for Factory research and exact replay."""

    record_id: UUID = Field(description="Unique record identifier supplied by the log manager")
    tenant_id: UUID | NonBlank = Field(description="Tenant boundary supplied with the record")
    received_timestamp: AwareDatetime = Field(description="Observed ingestion timestamp converted to UTC by the executor")
    raw_reference: NonBlank = Field(description="Immutable archive reference supplied independently of RAW evidence")


class FactoryInput(FactoryRecordMetadata):
    """Required record metadata plus the RAW-isolated typed taxonomy observation."""

    observation: TaxonomyObservation = Field(description="Typed normalized values, trusted metadata, lineage and parser releases")


class FactoryEventType(RegistryModel):
    """One reusable event-type value and its declarative candidate-module relations."""

    value: RegistryName = Field(description="Canonical event-type string stored in Core")
    description: NonBlank = Field(description="Semantic meaning used to select and reuse this dictionary entry")
    aliases: list[NonBlank] = Field(default_factory=list, description="Alternative observed names resolving to this canonical value")
    module_refs: list[RegistryName] = Field(
        default_factory=list,
        description="Candidate declarative modules associated with this type; applicability still has to be proven",
    )


class FactoryEventTypeDictionary(RegistryModel):
    """Versioned open event-type dictionary with aliases and many-to-many module references."""

    version: int = Field(default=1, ge=0, description="Monotonic dictionary version; zero marks a draft and is excluded from identity")
    values: list[FactoryEventType] = Field(default_factory=list, description="Canonical values, aliases and module relations")
    content_hash: str = Field(default="", description="Canonical content identity filled by identified()")

    @model_validator(mode="after")
    def check_content_hash(self) -> "FactoryEventTypeDictionary":
        if self.content_hash and self.content_hash != self.compute_content_hash():
            raise ValueError("factory_content_hash_mismatch")
        return self

    def compute_content_hash(self) -> str:
        """Hash canonical dictionary content without release numbering or collection order."""
        values = []
        for item in self.values:
            dumped = item.model_dump(mode="json")
            dumped["aliases"] = sorted(dumped["aliases"])
            dumped["module_refs"] = sorted(dumped["module_refs"])
            values.append(dumped)
        values.sort(key=lambda item: item["value"])
        return canonical_hash({"values": values})

    def identified(self) -> "FactoryEventTypeDictionary":
        """Return a copy carrying the canonical dictionary content hash."""
        return self.model_copy(update={"content_hash": self.compute_content_hash()})


class FactoryMappingRule(RegistryModel):
    """One normalized-field or constant mapping consumed by Core or any declarative module."""

    target: RegistryName = Field(description="Core optional field name or field declared by the containing module")
    source_kind: Literal["constant", "normalized_field"] = Field(
        description="Whether source names a typed normalized field or constant supplies the value",
    )
    source: RegistryName | None = Field(
        default=None,
        description="Required normalized field name only for normalized_field rules; never holds a constant value",
    )
    constant: object | None = Field(
        default=None,
        description="Required non-null authored value only for constant rules; use this key, not source or value",
    )
    value_map: dict[str, object] | None = Field(
        default=None,
        description="Exact post-transform source keys to declared output values; unknown keys are errors",
    )
    transforms: list[FactoryTransform] = Field(
        default_factory=list,
        description="Ordered generic string representations applied before value_map and type validation",
    )
    timezone: str | None = Field(
        default=None,
        description="Explicit IANA zone used only to interpret a naive timestamp source",
    )


class FactoryMappingEvidence(RegistryModel):
    """Exact positive evidence for the complete Core and applied-module projection."""

    input: FactoryInput = Field(description="Record metadata and typed observation used for deterministic replay")
    expected_core: FactoryCore = Field(description="Complete expected Core including empty or nullable unknown values")
    expected_modules: dict[str, dict[str, object]] = Field(
        default_factory=dict,
        description="Exact expected field values keyed by applied module name; absence means no applied modules",
    )


class FactoryMappingDefinition(RegistryModel):
    """Core mapping pinned to one parser identity and normalization release."""

    parser_id: ParserId = Field(description="Scoped parser identifier owning this mapping")
    normalization_release: int = Field(ge=0, description="Normalization Registry release used by this mapping")
    mappings: list[FactoryMappingRule] = Field(
        default_factory=list,
        description="Rules for event_timestamp, event_type, event_severity and message only",
    )
    unused_normalized_reasons: dict[str, NonBlank] | None = Field(
        default=None,
        description="Concrete reason for an exact duplicate emitted by another normalized field; unique values must be mapped",
    )
    evidence: list[FactoryMappingEvidence] = Field(min_length=1, description="Exact complete-Core positive replay cases")


class FactoryCondition(RegistryModel):
    """One closed predicate over typed normalized metadata, presence or an exact observed value."""

    field: RegistryName = Field(description="Normalized field inspected by the predicate")
    equals: object | None = Field(default=None, description="Required exact type-strict normalized value")
    one_of: list[object] | None = Field(default=None, description="Closed set of acceptable type-strict normalized values")
    present: bool | None = Field(default=None, description="Required presence or absence of a non-null normalized value")
    field_type: FieldType | None = Field(default=None, description="Required trusted normalized FieldDefinition type")


class FactoryApplicability(RegistryModel):
    """Positive and negative normalized/parser proof required before a candidate module may run."""

    parser_ids: list[ParserId] = Field(default_factory=list, description="Optional closed set of compatible parser identities")
    families: list[NonBlank] = Field(default_factory=list, description="Optional closed set of compatible parser families")
    all_of: list[FactoryCondition] = Field(min_length=1, description="Positive predicates that must all match")
    none_of: list[FactoryCondition] = Field(
        default_factory=list,
        description="Negative predicates that forbid application when any one matches",
    )

    @model_validator(mode="after")
    def reject_metadata_conditions(self) -> "FactoryApplicability":
        """Keep parser/family metadata in their dedicated closed scopes, not normalized-field predicates."""
        for condition in [*self.all_of, *self.none_of]:
            if condition.field in {"parser_id", "family"}:
                raise ValueError(f"factory_condition_metadata_forbidden:{condition.field}")
        return self


class FactoryModuleField(RegistryModel):
    """One model-authored typed module field with an explicit real consumer."""

    name: RegistryName = Field(description="Field name unique within the module")
    type: FieldType = Field(description="Canonical output value type validated by the generic executor")
    description: NonBlank = Field(description="Subject-matter meaning of the field")
    aliases: list[RegistryName] = Field(default_factory=list, description="Alternative field names available for registry reuse")
    consumer: NonBlank = Field(description="Concrete view, filter, aggregation or other justified consumer")
    required: bool = Field(
        default=True,
        exclude_if=lambda value: value is True,
        description="Whether a missing normalized source is an error; false omits only this optional output value",
    )


class FactoryPositiveModuleEvidence(RegistryModel):
    """Positive proof that a module applies and produces exact typed field values."""

    input: TaxonomyObservation = Field(description="Typed observation that must activate the module")
    expected_values: dict[str, object] = Field(description="Complete exact expected module field mapping")


class FactoryNegativeModuleEvidence(RegistryModel):
    """Negative proof documenting an observation where the module must not activate."""

    input: TaxonomyObservation = Field(description="Typed observation that must fail module applicability")
    reason: NonBlank = Field(description="Concrete applicability boundary demonstrated by this negative case")


class FactoryModuleDefinition(RegistryModel):
    """Fully model-authored subject-matter extension executed without per-module Python code."""

    name: RegistryName = Field(description="Unique module name referenced by event-type dictionary entries")
    description: NonBlank = Field(description="Subject-matter purpose and applicability boundary of the module")
    aliases: list[RegistryName] = Field(default_factory=list, description="Alternative module names available for registry reuse")
    fields: list[FactoryModuleField] = Field(min_length=1, description="Typed fields justified by explicit consumers")
    applicability: FactoryApplicability = Field(description="Positive and negative conditions evaluated after module_refs selection")
    mappings: list[FactoryMappingRule] = Field(min_length=1, description="Complete declarative normalized/constant field mappings")
    positive_evidence: list[FactoryPositiveModuleEvidence] = Field(
        min_length=1,
        description="Exact successful applicability and output replay cases",
    )
    negative_evidence: list[FactoryNegativeModuleEvidence] = Field(
        min_length=1,
        description="Cases proving that incompatible observations do not activate the module",
    )
    content_hash: str = Field(default="", description="Canonical module content identity filled by identified()")

    @model_validator(mode="after")
    def check_content_hash(self) -> "FactoryModuleDefinition":
        if self.content_hash and self.content_hash != self.compute_content_hash():
            raise ValueError("factory_content_hash_mismatch")
        return self

    def compute_content_hash(self) -> str:
        """Hash all schema, mapping, applicability and evidence content canonically."""
        payload = self.model_dump(mode="json", exclude={"content_hash"})
        payload["aliases"] = sorted(payload["aliases"])
        payload["fields"] = sorted(payload["fields"], key=lambda item: item["name"])
        for item in payload["fields"]:
            item["aliases"] = sorted(item["aliases"])
        payload["mappings"] = sorted(payload["mappings"], key=lambda item: item["target"])
        for key in ("positive_evidence", "negative_evidence"):
            payload[key] = sorted(payload[key], key=canonical_hash)
        applicability = payload["applicability"]
        for key in ("parser_ids", "families"):
            applicability[key] = sorted(applicability[key])
        for key in ("all_of", "none_of"):
            applicability[key] = sorted(applicability[key], key=canonical_hash)
        return canonical_hash(payload)

    def identified(self) -> "FactoryModuleDefinition":
        """Return a copy carrying the canonical module content hash."""
        return self.model_copy(update={"content_hash": self.compute_content_hash()})


class FactorySnapshot(RegistryModel):
    """Content-addressed Factory Registry release containing Core mappings and ordinary modules."""

    version: int = Field(default=0, ge=0, description="Monotonic Factory release number excluded from content identity")
    core_schema_version: Literal[1, 2] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Core schema used for content identity; null preserves legacy v1 release hashes",
    )
    event_types: FactoryEventTypeDictionary = Field(description="Versioned event-type dictionary and module candidate relations")
    modules: list[FactoryModuleDefinition] = Field(
        min_length=1,
        description="Model-authored modules; mandatory origin_v1 is executed exactly like every other extension",
    )
    mappings: list[FactoryMappingDefinition] = Field(
        default_factory=list,
        description="Core mappings pinned to parser and normalization releases",
    )
    content_hash: str = Field(default="", description="Canonical Factory Registry content identity filled by identified()")

    @model_validator(mode="after")
    def check_snapshot(self) -> "FactorySnapshot":
        if FACTORY_ORIGIN_MODULE not in {module.name for module in self.modules}:
            raise ValueError(f"factory_required_module_missing:{FACTORY_ORIGIN_MODULE}")
        if self.content_hash and self.content_hash != self.compute_content_hash():
            raise ValueError("factory_content_hash_mismatch")
        return self

    def compute_content_hash(self) -> str:
        """Hash all consumed definitions independently of registry collection order and release versions."""
        mappings = [
            item.model_dump(
                mode="json",
                exclude=set() if item.unused_normalized_reasons is not None else {"unused_normalized_reasons"},
            )
            for item in self.mappings
        ]
        mappings.sort(key=lambda item: (item["parser_id"], item["normalization_release"], canonical_hash(item)))
        return canonical_hash({
            "core_schema_version": self.core_schema_version or 1,
            "event_types": self.event_types.compute_content_hash(),
            "modules": sorted((item.compute_content_hash() for item in self.modules)),
            "mappings": mappings,
        })

    def identified(self) -> "FactorySnapshot":
        """Recursively identify dictionary and module content, then identify the complete snapshot."""
        candidate = self.model_copy(update={
            "event_types": self.event_types.identified(),
            "modules": [item.identified() for item in self.modules],
            "content_hash": "",
        })
        return candidate.model_copy(update={"content_hash": candidate.compute_content_hash()})


class FactoryReuseReview(RegistryModel):
    """Reuse-first justification required before a genuinely new event-type value can be published."""

    value: RegistryName = Field(description="New canonical event-type value being justified")
    considered: list[RegistryName] = Field(min_length=1, description="Existing canonical values explicitly evaluated for reuse")
    reason: NonBlank = Field(description="Concrete semantic reason none of the considered existing values is suitable")


class FactoryModuleReuseReview(RegistryModel):
    """Reuse-first justification for a new generic or genuinely specialized module schema."""

    name: RegistryName = Field(description="New module name being justified")
    considered: list[RegistryName] = Field(min_length=1, description="Existing modules explicitly evaluated for semantic reuse")
    reason: NonBlank = Field(description="Why existing modules cannot hold the facts and why the new boundary is as general as possible")


class FactoryRegistryDraft(RegistryModel):
    """Version-zero declarative candidate pinned to one exact active Factory release."""

    base_factory_release: int = Field(ge=0, description="Active Factory release number from which the draft was derived")
    base_factory_content_hash: str = Field(description="Exact active Factory content hash from which the draft was derived")
    candidate: FactorySnapshot = Field(description="Version-zero candidate with version-zero event-type dictionary")
    reuse_reviews: list[FactoryReuseReview] = Field(
        default_factory=list,
        description="Reuse-first evidence required for every newly introduced canonical event type",
    )
    module_reuse_reviews: list[FactoryModuleReuseReview] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Module reuse evidence for new schemas; null only for legacy drafts without module review metadata",
    )


class FactoryPublicationResult(RegistryModel):
    """Pure publication-gate outcome; persistence remains outside the deterministic engine."""

    ok: bool = Field(description="True exactly when all draft, evolution and regression gates passed")
    release: FactorySnapshot | None = Field(default=None, description="Newly identified monotonic release, or null on rejection")
    errors: list[str] = Field(default_factory=list, description="Stable ordered draft, dictionary and evidence errors")


class FactoryAppliedModule(RegistryModel):
    """One applicable module with its purpose, field semantics, values and exact registry identity."""

    name: RegistryName = Field(description="Canonical module name selected through event-type module_refs")
    description: NonBlank | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Model-authored purpose and semantic boundary of the module; absent only in legacy archived results",
    )
    fields: list[FactoryModuleField] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="Typed field meanings, aliases and consumers copied from the exact module; absent only in legacy archives",
    )
    content_hash: str = Field(description="Content hash of the exact declarative module definition applied")
    values: dict[str, object] = Field(description="Complete typed field values produced by generic declarative mappings")


class FactoryLineage(RegistryModel):
    """Complete derivation of one emitted Core or module value, including upstream provenance."""

    field: str = Field(description="Qualified output target: core.<field> or <module>.<field>")
    value: object = Field(description="Final emitted value after transforms, dictionary resolution and type conversion")
    source_kind: Literal["record_metadata", "constant", "normalized_field"] = Field(
        description="Record metadata, authored constant or normalized-field source",
    )
    source_value: object = Field(description="Value before declarative transforms and target conversion")
    normalized_field: RegistryName | None = Field(default=None, description="Normalized source name when applicable")
    constant: object | None = Field(default=None, description="Authored constant when source_kind=constant")
    value_map: dict[str, object] | None = Field(default=None, description="Complete value map declared by the applied rule")
    value_map_key: str | None = Field(default=None, description="Canonical post-transform key selected in value_map")
    transforms: list[FactoryTransform] = Field(default_factory=list, description="Generic transforms applied in declared order")
    timezone: str | None = Field(default=None, description="Explicit zone used for a naive timestamp")
    normalized_lineage: Provenance | None = Field(
        default=None,
        description="Upstream Normalization Provenance preserved for a normalized source",
    )
    resolved_event_type_aliases: list[str] = Field(
        default_factory=list,
        description="Dictionary aliases resolved into canonical values for this Core event_type mapping",
    )


class FactoryReleaseIdentities(RegistryModel):
    """Exact upstream, Factory release and event-type dictionary identities used for replay."""

    parser_release: int = Field(ge=0, description="Parser Registry release that produced the observation")
    normalization_release: int = Field(ge=0, description="Normalization Registry release pinned by the mapping")
    factory_release: int = Field(ge=0, description="Factory Registry release number")
    factory_content_hash: str = Field(description="Exact Factory Registry snapshot content hash")
    event_type_dictionary_version: int = Field(ge=0, description="Applied dictionary version; zero appears only in rejected draft diagnostics")
    event_type_dictionary_content_hash: str = Field(description="Exact event-type dictionary content hash")


class FactoryResult(RegistryModel):
    """Successful Factory projection content, without diagnostics or special extension containers."""

    core: FactoryCore = Field(description="Stable ten-field Core with semantic types and applied module names")
    applied_modules: list[FactoryAppliedModule] = Field(
        default_factory=list,
        description="Completely mapped modules selected by refs and proven applicable",
    )
    lineage: list[FactoryLineage] = Field(description="Provenance for required Core facts and every emitted optional/module value")
    releases: FactoryReleaseIdentities = Field(description="Exact release and dictionary identities required for replay")


class FactoryExecutionResult(RegistryModel):
    """Deterministic execution envelope separating Factory projection content from diagnostics."""

    ok: bool = Field(description="True exactly when errors is empty")
    result: FactoryResult = Field(description="Core and any fully successful modules; failed modules are never partially emitted")
    errors: list[str] = Field(default_factory=list, description="Stable ordered catalogued registry, mapping and applicability errors")


class FactoryArchiveEnvelope(RegistryModel):
    """Versioned immutable archive contract joining exact input, normalization and successful Factory output."""

    schema_version: Literal[1] = Field(description="Archive envelope contract version")
    input: FactoryInput = Field(description="Exact record metadata and typed observation used by apply_factory")
    normalization: NormalizationResult = Field(description="Complete NormalizationResult that produced the typed observation")
    expected: FactoryResult = Field(description="Complete successful FactoryResult independently replayed before archiving")
    content_hash: str = Field(default="", description="Canonical envelope content identity filled by identified()")

    @model_validator(mode="after")
    def check_content_hash(self) -> "FactoryArchiveEnvelope":
        if self.content_hash and self.content_hash != self.compute_content_hash():
            raise ValueError("factory_content_hash_mismatch")
        return self

    def compute_content_hash(self) -> str:
        """Hash every archived field and exclude only the identity field itself."""
        return canonical_hash(self.model_dump(mode="json", exclude={"content_hash"}))

    def identified(self) -> "FactoryArchiveEnvelope":
        """Return the exact archive envelope with its canonical content identity."""
        return self.model_copy(update={"content_hash": self.compute_content_hash()})


class FactoryPersistenceResult(RegistryModel):
    """Sanitized Factory archive/Core persistence outcome containing logical identities only."""

    ok: bool = Field(description="True exactly when archive, catalog and ClickHouse Core read-back all succeeded")
    state: Literal["failed", "archived", "core_failed", "core_ready"] = Field(
        description="Durable persistence stage reached by this record; core_failed is retryable",
    )
    tenant_id: UUID | NonBlank = Field(description="Logical tenant boundary used by every catalog and Core read")
    record_id: UUID = Field(description="Logical record identifier within the tenant")
    content_hash: str = Field(description="Canonical FactoryArchiveEnvelope identity")
    deduplicated: bool = Field(
        default=False,
        description="True when the exact tenant/record/content operation was already fully durable",
    )
    errors: list[str] = Field(default_factory=list, description="Sanitized catalogued persistence errors without paths or DSNs")
