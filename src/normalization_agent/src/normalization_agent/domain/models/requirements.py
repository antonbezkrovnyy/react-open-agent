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
    """Контракт ожидаемого parser-поля: тип, границы, детерминированная grammar декомпозиции."""

    type: FieldType = Field(description="Тип ожидаемого поля")
    nullable: bool = Field(default=False, description="Допустимо ли отсутствие значения")
    minimum: float | None = Field(default=None, description="Нижняя граница числового значения или None")
    maximum: float | None = Field(default=None, description="Верхняя граница числового значения или None")
    grammar: str = Field(default="", max_length=2000, description="Детерминированная grammar извлечения; обязательна при декомпозиции capture")
    source_capture: str | None = Field(default=None, description="Capture JSON Pointer источника при декомпозиции существующего capture")
    keep_raw: bool = Field(default=False, description="Сохранять исходный capture при декомпозиции (обязательно при source_capture)")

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
    """Golden-тест требования: raw-строка и ожидаемое извлечённое поле."""

    raw: str = Field(min_length=1, description="Наблюдаемая строка")
    expected: dict[str, object] = Field(min_length=1, description="Ожидаемые поля после parser-изменения")


class RequirementEvidence(RegistryModel):
    """Доказательство потребности: реальные строки выборки и покрытие семейства."""

    sample_rows: list[str] = Field(min_length=1, description="Дословные наблюдаемые строки-примеры")
    coverage: float = Field(ge=0, le=1, description="Доля строк семейства с признаком поля (0..1)")


class RequirementImpact(RegistryModel):
    """Влияние требования на потребителей: масштаб заблокированных записей и приоритет."""

    blocked_records: int = Field(ge=1, description="Число заблокированных нормализацией записей")
    family_volume: int = Field(ge=1, description="Объём семейства событий в выборке")
    consumer: str = Field(min_length=1, description="Кто страдает без поля (конвейер/отчёт)")
    priority: Literal["low", "normal", "high"] = Field(default="normal", description="Приоритет требования")

    @model_validator(mode="after")
    def check_volume(self):
        if self.blocked_records > self.family_volume:
            raise ValueError("blocked_records_cannot_exceed_family_volume")
        if not self.consumer.strip():
            raise ValueError("consumer_required")
        return self


class RequirementTransition(RegistryModel):
    """Запись state-machine: переход требования из статуса в статус."""

    from_status: RequirementStatus = Field(description="Статус до перехода")
    to_status: RequirementStatus = Field(description="Статус после перехода")
    at: str = Field(description="Момент перехода (ISO-время)")
    parser_release: int = Field(ge=0, description="Parser release на момент перехода")
    note: str = Field(default="", description="Пояснение перехода")


class ExtractionRequirement(RegistryModel):
    """Единица работы extraction-контура: «парсер не извлекает поле, вот доказательства и ожидаемый выход»."""

    requirement_id: str = Field(default="", description="Content-id требования; заполняется через identified()")
    family_id: str = Field(min_length=1, description="Идентификатор семейства событий источника")
    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Scoped parser_id, к которому относится требование")
    field: str = Field(pattern=NAME.pattern, description="Имя ожидаемого parser-поля")
    expected_contract: ExpectedFieldContract = Field(description="Контракт ожидаемого поля")
    evidence: RequirementEvidence = Field(description="Доказательства потребности")
    golden_tests: list[GoldenTest] = Field(min_length=1, description="Golden-тесты будущего parser-изменения")
    impact: RequirementImpact = Field(description="Влияние на потребителей")
    status: RequirementStatus = Field(default="proposed", description="Текущий статус state-machine")
    base_parser_release: int = Field(ge=0, description="Parser release, на котором доказано требование")
    parser_release: int = Field(default=0, ge=0, description="Parser release, внедривший поле (0 до implementation)")
    revision: int = Field(default=0, ge=0, description="Ревизия требования в history")
    history: list[RequirementTransition] = Field(default_factory=list, description="Журнал переходов статуса")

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
