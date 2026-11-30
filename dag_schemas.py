from typing import Any, Literal

from pydantic import Field, model_validator

from schemas import FieldConstraint, Observation, RecordField, Response, SchemaModel


class GrokRevision(SchemaModel):
    name: str
    revision: int = Field(ge=1)
    definition: str = Field(min_length=1)
    description: str = Field(min_length=1)
    positive_examples: list[str] = Field(min_length=1)
    negative_examples: list[str] = Field(min_length=1)
    dependencies: dict[str, str] = Field(default_factory=dict)
    revision_id: str = Field(default="", description="Content hash of definition and pinned dependency revision IDs.")


class ParserNode(SchemaModel):
    node_id: str = Field(min_length=1)
    role: Literal["envelope", "payload", "message"]
    semantic_family: str = Field(min_length=1)


class NodeRef(SchemaModel):
    node_id: str = Field(min_length=1)
    revision_id: str = Field(min_length=1)


class ParserRevision(SchemaModel):
    node: ParserNode
    revision: int = Field(ge=1)
    revision_id: str = Field(default="")
    pattern: str | None = Field(
        default=None,
        description="Grok fullmatch for the node input; null is an identity payload-owner transform.",
    )
    grok: dict[str, str] = Field(
        default_factory=dict,
        description="Pinned Grok revision IDs by semantic pattern name.",
    )
    record_schema: list[RecordField] = Field(default_factory=list)
    constraints: list[FieldConstraint] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)


class CompositionEdge(SchemaModel):
    parent: NodeRef
    child: NodeRef
    source: str = Field(
        min_length=1,
        description="Capture containing the child input, or $input for identity payload-owner forwarding.",
    )
    constraints: list[FieldConstraint] = Field(default_factory=list)


class ParserBundle(SchemaModel):
    bundle_id: str = Field(min_length=1)
    semantic_family: str = Field(min_length=1)
    revision: int = Field(ge=1)
    nodes: list[NodeRef] = Field(min_length=1)
    links: list[CompositionEdge] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    record_schema: list[RecordField] = Field(default_factory=list)
    constraints: list[FieldConstraint] = Field(default_factory=list)
    capture_fields: list[str] = Field(default_factory=list)
    status: Literal["draft", "validated", "published", "deprecated"] = "draft"
    compatibility: dict[str, Any] | None = None

    @model_validator(mode="after")
    def check_composition(self):
        if len(self.links) != len(self.nodes) - 1:
            raise ValueError("ParserBundle links must connect every adjacent node pair exactly once.")
        for index, link in enumerate(self.links):
            if link.parent != self.nodes[index] or link.child != self.nodes[index + 1]:
                raise ValueError("ParserBundle links must follow the exact node revision path.")
        return self


class SemanticFamily(SchemaModel):
    family_id: str = Field(min_length=1)
    description: dict[str, Any] = Field(default_factory=dict)


class DispatchRule(SchemaModel):
    siblings: list[NodeRef] = Field(min_length=1)
    constraints: list[FieldConstraint] = Field(default_factory=list)


class Evidence(SchemaModel):
    observation: Observation
    parent_context: dict[str, str] = Field(default_factory=dict)
    captures: dict[str, str] = Field(default_factory=dict)
    spans: dict[str, list[int]] = Field(default_factory=dict)
    issues: list[str] = Field(default_factory=list)


class ValidationResult(SchemaModel):
    ok: bool
    evidence: list[Evidence] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)


class GrokAttempt(SchemaModel):
    name: str
    revision_id: str
    input: str
    status: str
    error: str | None = None
    confidence: Literal["confirmed", "candidate"] = "candidate"
    captures: dict[str, str] = Field(default_factory=dict)
    matched: str = ""
    residual: str = ""
    partial: bool = False
    span: list[int] | None = None
    issues: list[str] = Field(default_factory=list)


class GrokDiagnosis(SchemaModel):
    status: Literal["matched", "failed"]
    name: str
    revision_id: str
    input: str
    attempts: list[GrokAttempt] = Field(default_factory=list)
    failing_path: list[str] = Field(default_factory=list)


class NodeAttempt(SchemaModel):
    bundle_id: str
    node_id: str
    revision_id: str
    status: str
    error: str | None = None
    captures: dict[str, str] = Field(default_factory=dict)
    matched: str = ""
    residual: str = ""
    partial: bool = False
    span: list[int] | None = None
    issues: list[str] = Field(default_factory=list)


class NodeDiagnosis(SchemaModel):
    status: Literal["matched", "failed"]
    raw: str
    bundle_id: str
    depth: int = Field(ge=0)
    parent: NodeRef | None = None
    failed_node: NodeRef
    input_path: str
    input_value: str
    parent_captures: dict[str, str] = Field(default_factory=dict)
    attempts: list[NodeAttempt] = Field(default_factory=list)
    grok: list[GrokDiagnosis] = Field(default_factory=list)
    result: dict[str, Any] | None = None


class ResearchReport(SchemaModel):
    response: Response
    decision: Literal["reuse", "extend_layer", "new_variant", "new_family", "unknown"]
