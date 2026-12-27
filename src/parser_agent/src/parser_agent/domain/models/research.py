"""Модели исследования и вердикта LLM-агента.

Всё, что приходит от LLM: отчёт исследования незнакомого формата (`ResearchReport`
с его частями) и вердикт по RAW-строке (`ParserResponse`). Их JSON Schema уходит
в системный промпт агента. Ядро реестра — в `registry.py`.
"""
import re
from typing import Literal as TypingLiteral

from pydantic import Field, model_validator

from .primitives import CONFIDENCE, PARSER_ID, RegistryModel
from .registry import FieldSpec


MP_XP_ID = PARSER_ID
MP_XP_FAMILY = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)*$")
PARSER_OBSERVATION_FIELDS = frozenset({"msgid", "time"})


class StructureNode(RegistryModel):
    """Узел структуры исследования: путь + формат + преобразование."""

    path: str = Field(min_length=1, description="Путь (JSON Pointer или идентификатор)")
    format: str = Field(min_length=1, description="Формат на этом пути")
    transform: str | None = Field(default=None, description="Преобразование (опционально)")
    confidence: CONFIDENCE = Field(description="Уверенность (обязательное)")


class FormatFeature(RegistryModel):
    """Особенность формата: свойство → следствие."""

    property: str = Field(min_length=1, description="Свойство формата")
    implication: str = Field(min_length=1, description="Что из этого следует")
    confidence: CONFIDENCE = Field(description="Уверенность")


class Pitfall(RegistryModel):
    """Грабля: механизм проблемы и как её обойти."""

    name: str = Field(min_length=1, description="Название грабли")
    mechanism: str = Field(min_length=1, description="Почему это происходит")
    remediation: str = Field(min_length=1, description="Как обойти")


class Uncertainty(RegistryModel):
    """Неопределённость: утверждение + какой контекст нужен."""

    claim: str = Field(min_length=1, description="Утверждение")
    confidence: CONFIDENCE = Field(description="Уверенность")
    field: str | None = Field(default=None, description="К какому полю относится")
    required_context: str = Field(default="", description="Какой контекст нужен для разрешения")
    sources: list[str] = Field(default_factory=list, description="Источники неопределённости")


class ResearchReport(RegistryModel):
    """Результат исследования незнакомого формата."""

    essence: str = Field(min_length=1, description="Суть формата (одно предложение)")
    structure: list[StructureNode] = Field(min_length=1, description="Узлы структуры (путь + формат)")
    strategy: list[str] = Field(default_factory=list, description="Стратегия разбора")
    record_schema: list[FieldSpec] = Field(min_length=1, description="Схема выходной записи")
    format_features: list[FormatFeature] = Field(default_factory=list, description="Особенности формата")
    pitfalls: list[Pitfall] = Field(default_factory=list, description="Грабли")
    uncertainties: list[Uncertainty] = Field(default_factory=list, description="Неопределённости")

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


class MpParserResponse(RegistryModel):
    """Result of the separate XP-only Parser workflow, never a Native Registry verdict."""

    decision: TypingLiteral["reuse", "new_formula", "unknown"] = Field(
        description="Whether official replay reused an existing formula, accepted a new one, or stayed unknown",
    )
    parser_id: str | None = Field(default=None, description="XP parser identifier required for an accepted formula")
    family: str | None = Field(default=None, description="XP parser family used for scoped candidate reuse")
    log_description: str = Field(default="", description="Observed RAW format description without guessed semantics")
    reason: str = Field(min_length=1, description="Evidence-based explanation of the XP outcome")
    formula_sha256: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        description="SHA-256 of the exact accepted formula.xp; absent for unknown",
    )

    @model_validator(mode="after")
    def check_decision(self):
        if self.decision == "unknown":
            if self.parser_id is not None or self.family is not None or self.formula_sha256 is not None:
                raise ValueError("unknown_mp_response_with_formula")
            return self
        if not self.parser_id or not self.family or not self.formula_sha256:
            raise ValueError("accepted_mp_response_incomplete")
        if not MP_XP_ID.fullmatch(self.parser_id) or not MP_XP_FAMILY.fullmatch(self.family):
            raise ValueError("parser_id_family_mismatch")
        if self.parser_id != self.family and not self.parser_id.startswith((f"{self.family}.", f"{self.family}_")):
            raise ValueError("parser_id_family_mismatch")
        return self


class ParserResponse(RegistryModel):
    """Решение LLM-агента по RAW-строке. Схема уходит в системный промпт."""

    decision: TypingLiteral["reuse", "extend", "new_branch", "unknown"] = Field(description="Решение: повторить/расширить/новая ветка/неизвестно")
    parser_id: str | None = Field(default=None, description="Идентификатор парсера (обязателен при decision ≠ unknown)")
    log_description: str = Field(default="", description="Описание лога")
    reason: str = Field(min_length=1, description="Обоснование решения")
    research_report: ResearchReport | None = Field(default=None, description="Отчёт исследования: обязателен при decision='extend'/'new_branch', отсутствует при 'unknown', необязателен при 'reuse'")

    @model_validator(mode="after")
    def check_decision(self):
        if self.decision == "unknown" and self.parser_id is not None:
            raise ValueError("unknown response must not reference a parser")
        if self.decision != "unknown" and self.parser_id is None:
            raise ValueError("accepted response requires parser_id")
        return self
