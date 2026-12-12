"""Модели extraction-требования: контракт ожидаемого поля, evidence, golden, impact, переходы.

Требование — единица работы extraction-контура: «парсер не извлекает поле, вот
доказательства и ожидаемый выход». Здесь только форма данных; гейты — в engine,
state-machine переходов — в storage/services.
"""
import json
from typing import Literal

from pydantic import Field, model_validator

from normalization_agent.domain.models.registry import FieldType
from parser_agent.domain.models.primitives import NAME, PARSER_ID, RegistryModel, canonical_hash


MAX_REQUIREMENT_RAW_CHARS = 10000
MAX_REQUIREMENT_GOLDEN_TESTS = 100
MAX_REQUIREMENT_SAMPLE_ROWS = 1000


RequirementStatus = Literal[
    "proposed",
    "evidence_validated",
    "accepted",
    "implemented",
    "regression_passed",
    "active",
    "rejected",
]


def raw_literal(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class ExpectedFieldContract(RegistryModel):
    type: FieldType
    nullable: bool = False
    minimum: float | None = None
    maximum: float | None = None
    grammar: str = Field(default="", max_length=2000)
    source_capture: str | None = None
    keep_raw: bool = False

    @model_validator(mode="after")
    def check_syntax_boundary(self):
        if self.grammar != self.grammar.strip():
            raise ValueError("grammar_must_not_have_surrounding_whitespace")
        if self.source_capture is not None:
            if not self.source_capture.startswith("$.") or len(self.source_capture) == 2:
                raise ValueError("source_capture_must_be_json_pointer")
            if not self.grammar:
                raise ValueError("grammar_required_for_capture_decomposition")
            if not self.keep_raw:
                raise ValueError("raw_capture_must_be_preserved")
        elif self.keep_raw:
            raise ValueError("keep_raw_requires_source_capture")
        return self


class GoldenTest(RegistryModel):
    raw: str = Field(min_length=1)
    expected: dict[str, object] = Field(min_length=1)


class RequirementEvidence(RegistryModel):
    sample_rows: list[str] = Field(min_length=1)
    coverage: float = Field(ge=0, le=1)


class RequirementImpact(RegistryModel):
    blocked_records: int = Field(ge=1)
    family_volume: int = Field(ge=1)
    consumer: str = Field(min_length=1)
    priority: Literal["low", "normal", "high"] = "normal"

    @model_validator(mode="after")
    def check_volume(self):
        if self.blocked_records > self.family_volume:
            raise ValueError("blocked_records_cannot_exceed_family_volume")
        if not self.consumer.strip():
            raise ValueError("consumer_required")
        return self


class RequirementTransition(RegistryModel):
    from_status: RequirementStatus
    to_status: RequirementStatus
    at: str
    parser_release: int = Field(ge=0)
    note: str = ""


class ExtractionRequirement(RegistryModel):
    requirement_id: str = ""
    family_id: str = Field(min_length=1)
    parser_id: str = Field(pattern=PARSER_ID.pattern)
    field: str = Field(pattern=NAME.pattern)
    expected_contract: ExpectedFieldContract
    evidence: RequirementEvidence
    golden_tests: list[GoldenTest] = Field(min_length=1)
    impact: RequirementImpact
    status: RequirementStatus = "proposed"
    base_parser_release: int = Field(ge=0)
    parser_release: int = Field(default=0, ge=0)
    revision: int = Field(default=0, ge=0)
    history: list[RequirementTransition] = Field(default_factory=list)

    def identified(self) -> "ExtractionRequirement":
        identity = canonical_hash({
            "family_id": self.family_id,
            "parser_id": self.parser_id,
            "field": self.field,
            "expected_contract": self.expected_contract.model_dump(mode="json"),
            "evidence": self.evidence.model_dump(mode="json"),
            "golden_tests": [GoldenTest.model_validate(item).model_dump(mode="json") for item in self.golden_tests],
            "impact": self.impact.model_dump(mode="json"),
            "base_parser_release": self.base_parser_release,
        })
        return self.model_copy(update={"requirement_id": identity})

    @property
    def dedup_key(self) -> str:
        return canonical_hash({
            "parser_id": self.parser_id,
            "field": self.field,
        })
