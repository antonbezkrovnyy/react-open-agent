from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SchemaModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StructureLayer(SchemaModel):
    path: str
    format: str
    role: Literal["envelope", "payload", "value"]
    transform: str | None
    confidence: Literal["observed", "inferred", "hypothesis"]


class RecordField(SchemaModel):
    name: str
    category: Literal["static", "dynamic"]
    type: str
    required: bool
    source: str


class FormatFeature(SchemaModel):
    property: str
    implication: str


class Pitfall(SchemaModel):
    name: str
    mechanism: str
    remediation: str


class GrokPattern(SchemaModel):
    name: str
    definition: str
    description: str
    positive_examples: list[str] = Field(default_factory=list)
    negative_examples: list[str] = Field(default_factory=list)


class GrokLayer(SchemaModel):
    name: str
    source: str
    pattern: str


class FieldConstraint(SchemaModel):
    field: str
    equals: str | int | float | bool | None = None
    allowed_when: dict[str, list[str]] = Field(default_factory=dict)
    required_when: dict[str, list[str]] = Field(default_factory=dict)
    description: str


class PipelineStage(SchemaModel):
    name: str
    codec: Literal["grok", "cef", "csv", "kv"]
    source: str
    params: dict[str, Any] = Field(default_factory=dict)


class ParserReference(SchemaModel):
    family_id: str = Field(min_length=1)
    revision: int = Field(ge=1)


class Response(SchemaModel):
    essence: str
    structure: list[StructureLayer]
    strategy: list[str]
    record_schema: list[RecordField]
    format_features: list[FormatFeature]
    pitfalls: list[Pitfall]
    decision: Literal["reuse", "new_variant", "new_family", "unknown"] | None = None
    parser: ParserReference | None


class ParserResult(SchemaModel):
    ok: bool
    captures: dict[str, str]
    residual: str
    error: str | None = None
    trace: list[dict[str, Any]] = Field(default_factory=list)
    failed_layer: str | None = None
    issues: list[str] = Field(default_factory=list)


class Observation(SchemaModel):
    raw: str
    expected: dict[str, str | int | float | bool] = Field(default_factory=dict)


class ParserBaseline(SchemaModel):
    family_id: str | None = None
    revision: int | None = Field(default=None, ge=1)
    kind: Literal["grok", "pipeline"] = "grok"
    layers: list[GrokLayer] = Field(default_factory=list)
    patterns: dict[str, str] = Field(default_factory=dict)
    stages: list[PipelineStage] = Field(default_factory=list)
    record_schema: list[RecordField] = Field(default_factory=list)
    observations: list[Observation] = Field(default_factory=list)
    constraints: list[FieldConstraint] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_kind(self):
        if self.kind == "grok" and self.stages:
            raise ValueError("Grok baseline cannot contain stages")
        if self.kind == "pipeline" and (self.layers or self.patterns):
            raise ValueError("Pipeline baseline cannot contain Grok layers/patterns")
        return self
