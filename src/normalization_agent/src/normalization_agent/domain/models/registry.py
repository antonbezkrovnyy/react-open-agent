from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import NAME, PARSER_ID, RegistryModel, canonical_hash


FieldType = Literal["string", "integer", "number", "boolean", "ip", "timestamp", "json"]
SourceKind = Literal["capture", "constant", "lookup", "computed", "parser"]
PARSER_METADATA_SOURCES = frozenset({"parser_id", "family", "parser_release"})
UnknownPolicy = Literal["error", "unknown", "passthrough"]
ConflictPolicy = Literal["error", "require_equal", "first_wins", "last_wins"]


class SemanticValue(RegistryModel):
    value: object
    description: str = Field(min_length=1)
    description_en: str = ""


class ValueSet(RegistryModel):
    name: str = Field(pattern=NAME.pattern)
    description: str = Field(min_length=1)
    description_en: str = ""
    values: list[SemanticValue] = Field(min_length=1)
    id: str = Field(default="", description="Content-hash; заполняется через identified()")

    @model_validator(mode="after")
    def check_values(self):
        serialized = [repr(item.value) for item in self.values]
        if len(set(serialized)) != len(serialized):
            raise ValueError("semantic values must be unique")
        return self

    def identified(self) -> "ValueSet":
        return self.model_copy(update={
            "id": canonical_hash({"name": self.name, "values": [item.value for item in self.values]}),
        })


class FieldDefinition(RegistryModel):
    name: str = Field(pattern=NAME.pattern)
    description: str = Field(min_length=1)
    description_en: str = ""
    type: FieldType
    examples: list[object] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    value_set: str | None = None
    id: str = Field(default="", description="Content-hash; заполняется через identified()")

    @model_validator(mode="after")
    def check_aliases(self):
        if not self.description.strip():
            raise ValueError("field description must not be blank")
        if len(set(self.aliases)) != len(self.aliases):
            raise ValueError("field aliases must be unique")
        if self.name in self.aliases:
            raise ValueError("field name cannot be its own alias")
        return self

    def identified(self) -> "FieldDefinition":
        return self.model_copy(update={
            "id": canonical_hash({"name": self.name, "type": self.type, "value_set": self.value_set}),
        })


class LookupDefinition(RegistryModel):
    name: str = Field(pattern=NAME.pattern)
    description: str = Field(min_length=1)
    description_en: str = ""
    entries: dict[str, object] = Field(min_length=1)
    on_unknown: UnknownPolicy
    id: str = Field(default="", description="Content-hash; заполняется через identified()")

    def identified(self) -> "LookupDefinition":
        return self.model_copy(update={
            "id": canonical_hash({"name": self.name, "entries": self.entries, "on_unknown": self.on_unknown}),
        })


class NormalizationContext(RegistryModel):
    reference_time: datetime | None = None
    timezone: str | None = None
    timestamp_rollover: Literal["past", "future", "nearest"] = "past"
    metadata: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_reference_time(self):
        if self.reference_time is not None and self.reference_time.utcoffset() is None:
            raise ValueError("reference_time must include a timezone offset")
        return self


class TransformExample(RegistryModel):
    input: object
    expected: object
    context: NormalizationContext = Field(default_factory=NormalizationContext)


class TransformNegativeExample(RegistryModel):
    input: object
    error: str = Field(min_length=1)
    context: NormalizationContext = Field(default_factory=NormalizationContext)


class TransformDefinition(RegistryModel):
    name: str = Field(pattern=NAME.pattern)
    description: str = Field(min_length=1)
    description_en: str = ""
    input_type: FieldType
    output_type: FieldType
    output_fields: dict[str, FieldType] = Field(default_factory=dict)
    implementation: str = Field(min_length=1)
    positive_examples: list[TransformExample] = Field(min_length=1)
    negative_examples: list[TransformNegativeExample] = Field(min_length=1)

    id: str = Field(default="", description="Content-hash; заполняется через identified()")

    @model_validator(mode="after")
    def check_output(self):
        if self.output_fields and self.output_type != "json":
            raise ValueError("output_fields require output_type=json")
        return self

    def identified(self) -> "TransformDefinition":
        return self.model_copy(update={
            "id": canonical_hash({
                "name": self.name,
                "implementation": self.implementation,
                "input_type": self.input_type,
                "output_type": self.output_type,
                "output_fields": self.output_fields,
            }),
        })


class NormalizationCondition(RegistryModel):
    source: str = Field(min_length=1)
    equals: object = None
    one_of: list[object] | None = None
    present: bool | None = None

    @model_validator(mode="after")
    def check_condition(self):
        if not self.source.startswith("$.") and self.source != "$":
            raise ValueError("normalization condition source must be capture JSON Pointer")
        if self.equals is None and self.one_of is None and self.present is None:
            raise ValueError("normalization condition requires equals, one_of or present")
        return self


class MappingRule(RegistryModel):
    name: str = Field(pattern=NAME.pattern)
    field: str = Field(pattern=NAME.pattern)
    kind: SourceKind
    source: object
    sources: dict[str, str] | None = None
    lookup: str | None = None
    transform: str | None = None
    output: str | None = None
    conditions: list[NormalizationCondition] = Field(default_factory=list)
    priority: int = 0
    required: bool = True

    @model_validator(mode="after")
    def check_rule(self):
        if self.kind == "constant":
            if self.lookup is not None or self.transform is not None or self.output is not None or self.sources is not None:
                raise ValueError("constant rule cannot reference lookup, transform or sources")
            return self
        if self.sources is not None:
            if self.kind != "computed":
                raise ValueError("sources require kind=computed")
            if self.source is not None:
                raise ValueError("computed rule cannot combine source and sources")
            if not self.sources or any(not source.startswith("$.") or len(source) == 2 for source in self.sources.values()):
                raise ValueError("computed sources must be nonempty capture JSON Pointers")
            if self.transform is None:
                raise ValueError("computed rule requires transform reference")
            if self.lookup is not None:
                raise ValueError("lookup reference requires kind=lookup")
            return self
        if not isinstance(self.source, str) or not self.source:
            raise ValueError(f"{self.kind} rule requires a nonempty string source")
        if self.kind == "parser" and self.source not in PARSER_METADATA_SOURCES:
            allowed = ", ".join(sorted(PARSER_METADATA_SOURCES))
            raise ValueError(f"parser metadata source must be one of: {allowed}")
        if self.kind == "lookup" and self.lookup is None:
            raise ValueError("lookup rule requires lookup reference")
        if self.kind == "computed" and self.transform is None:
            raise ValueError("computed rule requires transform reference")
        if self.kind != "lookup" and self.lookup is not None:
            raise ValueError("lookup reference requires kind=lookup")
        if self.kind != "computed" and (self.transform is not None or self.output is not None):
            raise ValueError("transform and output require kind=computed")
        if self.kind in {"capture", "lookup"} and not self.source.startswith("$.") and self.source != "$":
            raise ValueError("capture and lookup sources must be JSON Pointer")
        if self.kind == "computed" and not self.source.startswith("$.") and self.source != "$":
            raise ValueError("computed source must be capture JSON Pointer; raw access is forbidden")
        return self


class NormalizationInput(RegistryModel):
    name: str = Field(pattern=NAME.pattern)
    description: str = Field(min_length=1)
    description_en: str = ""
    type: FieldType


class NormalizationComponent(RegistryModel):
    name: str = Field(pattern=NAME.pattern)
    description: str = Field(min_length=1)
    description_en: str = ""
    inputs: list[NormalizationInput] = Field(default_factory=list)
    rules: list[MappingRule] = Field(min_length=1)
    component_hash: str = ""

    @model_validator(mode="after")
    def check_component(self):
        input_names = [item.name for item in self.inputs]
        if len(set(input_names)) != len(input_names):
            raise ValueError("normalization component input names must be unique")
        rule_names = [item.name for item in self.rules]
        if len(set(rule_names)) != len(rule_names):
            raise ValueError("normalization component rule names must be unique")
        known = set(input_names)
        for rule in self.rules:
            sources = [condition.source for condition in rule.conditions]
            if rule.kind in {"capture", "lookup", "computed"} and isinstance(rule.source, str):
                sources.append(rule.source)
            if rule.sources:
                sources.extend(rule.sources.values())
            for source in sources:
                input_name = source[2:].split("/", 1)[0] if source.startswith("$.") else ""
                if input_name not in known:
                    raise ValueError(f"component source must reference declared input: {source}")
        return self

    def identified(self) -> "NormalizationComponent":
        return self.model_copy(update={"component_hash": self.content_hash()})

    def content_hash(self) -> str:
        return canonical_hash({
            "name": self.name,
            "inputs": [{"name": item.name, "type": item.type} for item in self.inputs],
            "rules": [item.model_dump(mode="json") for item in self.rules],
        })


class ComponentBinding(RegistryModel):
    name: str = Field(pattern=NAME.pattern)
    component: str = Field(pattern=NAME.pattern)
    component_hash: str = ""
    inputs: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_bindings(self):
        for source in self.inputs.values():
            if not source.startswith("$.") or len(source) == 2:
                raise ValueError("component bindings must use capture JSON Pointer")
        return self


class BoundMappingRule(MappingRule):
    component: str
    component_instance: str


class NormalizationEvidence(RegistryModel):
    raw: str = Field(min_length=1)
    context: NormalizationContext = Field(default_factory=NormalizationContext)
    expected: dict[str, object] = Field(default_factory=dict)
    lineage_required: bool = True
    exact: bool = True


class NormalizationDefinition(RegistryModel):
    parser_id: str = Field(pattern=PARSER_ID.pattern)
    parser_release: int = Field(ge=0)
    parser_schema_version: str = ""
    rules: list[MappingRule] = Field(default_factory=list)
    components: list[ComponentBinding] = Field(default_factory=list)
    required_fields: list[str] = Field(default_factory=list)
    allowed_fields: list[str] = Field(default_factory=list)
    conflict_policy: ConflictPolicy = "error"
    evidence: list[NormalizationEvidence] = Field(min_length=1)
    negative_evidence: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_profile(self):
        if not self.rules and not self.components:
            raise ValueError("normalization profile requires rules or components")
        binding_names = [binding.name for binding in self.components]
        if len(set(binding_names)) != len(binding_names):
            raise ValueError("component binding names must be unique")
        names = [rule.name for rule in self.rules]
        if len(set(names)) != len(names):
            raise ValueError("mapping rule names must be unique")
        if len(set(self.required_fields)) != len(self.required_fields):
            raise ValueError("required fields must be unique")
        if len(set(self.allowed_fields)) != len(self.allowed_fields):
            raise ValueError("allowed fields must be unique")
        return self


class NormalizationSnapshot(RegistryModel):
    version: int = Field(default=0, ge=0)
    normalization_fields: list[FieldDefinition] = Field(default_factory=list)
    value_sets: list[ValueSet] = Field(default_factory=list)
    lookups: list[LookupDefinition] = Field(default_factory=list)
    transforms: list[TransformDefinition] = Field(default_factory=list)
    normalization_components: list[NormalizationComponent] = Field(default_factory=list)
    normalization_profiles: list[NormalizationDefinition] = Field(default_factory=list)

    def identified(self) -> "NormalizationSnapshot":
        """Пересчитает content-id каждого кирпича (компонент — через component_hash)."""
        return self.model_copy(update={
            "normalization_fields": [item.identified() for item in self.normalization_fields],
            "value_sets": [item.identified() for item in self.value_sets],
            "lookups": [item.identified() for item in self.lookups],
            "transforms": [item.identified() for item in self.transforms],
            "normalization_components": [item.identified() for item in self.normalization_components],
        })

    def content_hash(self) -> str:
        # идентичность = содержимое: порядок внутри коллекций не значим
        def dumps(items, key):
            return sorted((item.model_dump(mode="json") for item in items), key=lambda item: item[key])
        return canonical_hash({
            "normalization_fields": dumps(self.normalization_fields, "name"),
            "value_sets": dumps(self.value_sets, "name"),
            "lookups": dumps(self.lookups, "name"),
            "transforms": dumps(self.transforms, "name"),
            "normalization_components": dumps(self.normalization_components, "name"),
            "normalization_profiles": dumps(self.normalization_profiles, "parser_id"),
        })


class Provenance(RegistryModel):
    field: str
    value: object
    source_kind: SourceKind
    source_values: dict[str, object] = Field(default_factory=dict)
    rule: str
    transform: str | None = None
    lookup: str | None = None
    evidence: list[str] = Field(default_factory=list)
    context: dict[str, object] = Field(default_factory=dict)
    parser_id: str
    input_type: str
    output_type: str
    coercion: str = "coerce_type"
    component: str | None = None
    component_instance: str | None = None


class NormalizationResult(RegistryModel):
    ok: bool
    parser_id: str
    raw: str
    context: NormalizationContext
    captures: dict[str, object]
    normalized: dict[str, object]
    lineage: list[Provenance]
    unused_captures: dict[str, object]
    errors: list[str] = Field(default_factory=list)
    parser_trace: list[dict] = Field(default_factory=list)
