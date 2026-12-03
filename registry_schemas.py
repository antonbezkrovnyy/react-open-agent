import hashlib
import json
import re
from typing import Literal as TypingLiteral

from pydantic import BaseModel, ConfigDict, Field, model_validator


NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*$")
PARSER_ID = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)+$")
CONFIDENCE = TypingLiteral["observed", "inferred", "hypothesis", "unknown"]


def canonical_hash(payload: object) -> str:
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


class RegistryModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Literal(RegistryModel):
    name: str = Field(pattern=NAME.pattern)
    values: list[str] = Field(min_length=1)
    description: str = ""
    negative_examples: list[str] = Field(min_length=1)
    id: str = ""

    @model_validator(mode="after")
    def check_values(self):
        if any(value == "" for value in self.values):
            raise ValueError("literal values must be nonempty")
        if len(set(self.values)) != len(self.values):
            raise ValueError("literal values must be unique")
        if set(self.values).intersection(self.negative_examples):
            raise ValueError("literal values and negative examples must be disjoint")
        return self

    def identified(self) -> "Literal":
        return self.model_copy(update={
            "id": canonical_hash({"name": self.name, "values": self.values}),
        })


class Atom(RegistryModel):
    name: str = Field(pattern=NAME.pattern)
    pattern: str = Field(min_length=1)
    description: str = ""
    positive_examples: list[str] = Field(min_length=1)
    negative_examples: list[str] = Field(min_length=1)
    id: str = ""

    def identified(self) -> "Atom":
        return self.model_copy(update={
            "id": canonical_hash({"name": self.name, "pattern": self.pattern}),
        })


class Composite(RegistryModel):
    name: str = Field(pattern=NAME.pattern)
    pattern: str = Field(min_length=1)
    syntax: TypingLiteral["grok", "tree"] = "grok"
    dependencies: dict[str, str] = Field(default_factory=dict)
    description: str = ""
    positive_examples: list[str] = Field(min_length=1)
    negative_examples: list[str] = Field(min_length=1)
    id: str = ""

    def identified(self) -> "Composite":
        return self.model_copy(update={
            "id": canonical_hash({
                "name": self.name,
                "pattern": self.pattern,
                "syntax": self.syntax,
                "dependencies": self.dependencies,
            }),
        })


class FieldSpec(RegistryModel):
    name: str = Field(min_length=1)
    source: str = Field(min_length=1)
    required: bool = True
    category: TypingLiteral["static", "dynamic"] = "dynamic"
    type: TypingLiteral["string", "integer", "ip", "hex", "timestamp", "boolean", "json"] = "string"
    role: TypingLiteral["terminal", "intermediate"] = "terminal"
    description: str = ""
    value: str | None = None
    confidence: CONFIDENCE = "inferred"
    sources: list[str] = Field(default_factory=list)
    allowed_when: dict[str, list[str]] = Field(default_factory=dict)
    required_when: dict[str, list[str]] = Field(default_factory=dict)


class StructureNode(RegistryModel):
    path: str = Field(min_length=1)
    format: str = Field(min_length=1)
    transform: str | None = None
    confidence: CONFIDENCE


class FormatFeature(RegistryModel):
    property: str = Field(min_length=1)
    implication: str = Field(min_length=1)
    confidence: CONFIDENCE


class Pitfall(RegistryModel):
    name: str = Field(min_length=1)
    mechanism: str = Field(min_length=1)
    remediation: str = Field(min_length=1)


class Uncertainty(RegistryModel):
    claim: str = Field(min_length=1)
    confidence: CONFIDENCE
    field: str | None = None
    required_context: str = ""
    sources: list[str] = Field(default_factory=list)


class ResearchReport(RegistryModel):
    essence: str = Field(min_length=1)
    structure: list[StructureNode] = Field(min_length=1)
    strategy: list[str] = Field(default_factory=list)
    record_schema: list[FieldSpec] = Field(min_length=1)
    format_features: list[FormatFeature] = Field(default_factory=list)
    pitfalls: list[Pitfall] = Field(default_factory=list)
    uncertainties: list[Uncertainty] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_cross_block_contract(self):
        paths = {node.path for node in self.structure}
        for field in self.record_schema:
            if field.source not in paths:
                raise ValueError(f"contract_source_mismatch:{field.name}:{field.source}")
            if field.name == "raw" and (field.category != "dynamic" or not field.required):
                raise ValueError("raw must be dynamic and required")
            if field.name in {"msg_id", "message_id"} and field.category == "static" and not field.required:
                raise ValueError("dispatch message id must be required")
        return self


class Stage(RegistryModel):
    kind: TypingLiteral["grok", "codec", "identity"] = "grok"
    role: TypingLiteral["envelope", "payload", "message"] | None = None
    source: str = Field(default="$raw", min_length=1)
    composite: str | None = None
    codec: TypingLiteral["cef", "csv", "kv", "json"] | None = None
    params: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_stage(self):
        if self.kind == "grok" and (not self.composite or self.codec is not None):
            raise ValueError("grok stage requires a composite and forbids codec")
        if self.kind == "codec" and (self.composite is not None or self.codec is None):
            raise ValueError("codec stage requires codec and forbids composite")
        if self.kind == "identity" and (self.composite is not None or self.codec is not None):
            raise ValueError("identity stage forbids composite and codec")
        return self


class SourceRef(RegistryModel):
    layer: str = Field(min_length=1)
    path: str = ""

    @model_validator(mode="after")
    def check_path(self):
        if self.path and not self.path.startswith("/"):
            raise ValueError("source path must be empty or JSON Pointer")
        return self


class Layer(RegistryModel):
    id: str = Field(pattern=r"[a-z][a-z0-9_]*$")
    source: str | SourceRef = Field(default="$raw")
    kind: TypingLiteral["grok", "codec"] = "grok"
    mode: TypingLiteral["fullmatch", "probe"] = "fullmatch"
    composite: str | None = None
    codec: TypingLiteral["cef", "csv", "kv", "json"] | None = None
    params: dict = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_layer(self):
        if self.kind == "grok" and (not self.composite or self.codec is not None):
            raise ValueError("grok layer requires a composite and forbids codec")
        if self.kind == "codec" and (self.composite is not None or self.codec is None):
            raise ValueError("codec layer requires codec and forbids composite")
        if self.mode == "probe" and self.kind == "codec" and self.codec != "json":
            raise ValueError("probe codec currently supports only json")
        return self


class EvidenceCase(RegistryModel):
    raw: str = Field(min_length=1)
    expected: dict[str, str] = Field(default_factory=dict)


class CaptureCondition(RegistryModel):
    field: str = Field(min_length=1)
    equals: str | None = None
    one_of: list[str] | None = None
    present: bool | None = None

    @model_validator(mode="after")
    def check_condition(self):
        if self.equals is None and self.one_of is None and self.present is None:
            raise ValueError("capture condition requires equals, one_of or present")
        return self


class ParserDefinition(RegistryModel):
    parser_id: str = Field(pattern=PARSER_ID.pattern)
    family: str = Field(min_length=1)
    stages: list[Stage] = Field(default_factory=list)
    layers: list[Layer] = Field(default_factory=list)
    applicability: list[CaptureCondition] = Field(default_factory=list)
    required_fields: list[str] = Field(min_length=1)
    record_schema: list[FieldSpec] = Field(default_factory=list)
    evidence: list[EvidenceCase] = Field(min_length=1)
    negative_evidence: list[str] = Field(min_length=1)
    description: str = ""

    @model_validator(mode="after")
    def check_parser(self):
        if bool(self.stages) == bool(self.layers):
            raise ValueError("parser requires exactly one of stages or layers")
        if self.stages and self.stages[0].source != "$raw":
            raise ValueError("first stage source must be $raw")
        if self.layers:
            identifiers = [layer.id for layer in self.layers]
            if len(set(identifiers)) != len(identifiers):
                raise ValueError("layer ids must be unique")
            roots = [layer for layer in self.layers if layer.source == "$raw"]
            if len(roots) != 1:
                raise ValueError("parser layers require exactly one $raw root")
            known = set(identifiers)
            for layer in self.layers:
                if isinstance(layer.source, str) and layer.source != "$raw":
                    raise ValueError(f"invalid_layer_source:{layer.source}")
                if isinstance(layer.source, SourceRef) and layer.source.layer not in known:
                    raise ValueError(f"unknown_source_layer:{layer.source.layer}")
            visiting = set()
            visited = set()
            by_id = {layer.id: layer for layer in self.layers}

            def visit(identifier: str):
                if identifier in visited:
                    return
                if identifier in visiting:
                    raise ValueError(f"layer_dependency_cycle:{identifier}")
                visiting.add(identifier)
                source = by_id[identifier].source
                if isinstance(source, SourceRef):
                    visit(source.layer)
                visiting.remove(identifier)
                visited.add(identifier)

            for identifier in identifiers:
                visit(identifier)
        if len(set(self.required_fields)) != len(self.required_fields):
            raise ValueError("required_fields must be unique")
        return self


class RegistrySnapshot(RegistryModel):
    version: int = Field(default=0, ge=0)
    family_descriptions: dict[str, str] = Field(default_factory=dict)
    literals: list[Literal] = Field(default_factory=list)
    atoms: list[Atom] = Field(default_factory=list)
    composites: list[Composite] = Field(default_factory=list)
    parsers: list[ParserDefinition] = Field(default_factory=list)

    def content_hash(self) -> str:
        return canonical_hash({
            "family_descriptions": self.family_descriptions,
            "literals": [item.model_dump(mode="json") for item in self.literals],
            "atoms": [item.model_dump(mode="json") for item in self.atoms],
            "composites": [item.model_dump(mode="json") for item in self.composites],
            "parsers": [item.model_dump(mode="json") for item in self.parsers],
        })


class ParserResponse(RegistryModel):
    decision: TypingLiteral["reuse", "extend", "new_branch", "unknown"]
    parser_id: str | None = None
    log_description: str = ""
    reason: str = Field(min_length=1)
    research_report: ResearchReport | None = None

    @model_validator(mode="after")
    def check_decision(self):
        if self.decision == "unknown" and self.parser_id is not None:
            raise ValueError("unknown response must not reference a parser")
        if self.decision != "unknown" and self.parser_id is None:
            raise ValueError("accepted response requires parser_id")
        return self
