"""Модели исследования и вердикта LLM-агента.

Всё, что приходит от LLM: отчёт исследования незнакомого формата (`ResearchReport`
с его частями) и вердикт по RAW-строке (`ParserResponse`). Их JSON Schema уходит
в системный промпт агента. Ядро реестра — в `registry.py`.
"""
from typing import Literal as TypingLiteral

from pydantic import Field, model_validator

from .primitives import CONFIDENCE, RegistryModel
from .registry import FieldSpec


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
