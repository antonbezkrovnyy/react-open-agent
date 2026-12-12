"""Модели discovery/dream-ответов: находки LLM как валидируемый контракт.

Discovery доверяет модели ровно настолько, насколько JSON проходит эту схему:
kind/severity закрыты литералами, недостающие поля отваливаются на валидации.
"""
from typing import Literal

from pydantic import Field

from parser_agent.domain.models.primitives import RegistryModel


class DreamFinding(RegistryModel):
    """Одна находка Dream с доказательствами; применение — право LLM-цикла, не отчёта."""

    kind: Literal["semantic_value_drift", "missing_event_timestamp", "contract_issue"] = Field(
        description="Тип находки: дрейф значений / отсутствующий timestamp события / проблема контракта")
    summary: str = Field(min_length=1, description="Краткое описание находки")
    evidence: list[str] = Field(min_length=1, description="Доказательства (raw/evidence-ссылки), минимум одно")
    action: str = Field(min_length=1, description="Предлагаемое действие для человека/цикла")
    parser_ids: list[str] = Field(min_length=1, description="Затронутые parser_id")
    field: str = Field(default="", description="Затронутое normalized-поле, если известно")
    canonical_form: str = Field(default="", description="Предлагаемая каноническая форма значения, если применимо")


class DreamDiscoveryResponse(RegistryModel):
    """Валидируемый контракт discovery: модель доверяется ровно на эту схему."""

    findings: list[DreamFinding] = Field(default_factory=list, description="Находки discovery")
    summary: str = Field(min_length=1, description="Итог наблюдения по строкам")
