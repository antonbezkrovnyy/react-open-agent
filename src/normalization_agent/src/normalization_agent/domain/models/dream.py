"""Модели discovery/dream-ответов: находки LLM как валидируемый контракт.

Discovery доверяет модели ровно настолько, насколько JSON проходит эту схему:
kind/severity закрыты литералами, недостающие поля отваливаются на валидации.
"""
from typing import Literal

from pydantic import Field

from parser_agent.domain.models.primitives import RegistryModel


class DreamFinding(RegistryModel):
    kind: Literal["semantic_value_drift", "missing_event_timestamp", "contract_issue"]
    summary: str = Field(min_length=1)
    evidence: list[str] = Field(min_length=1)
    action: str = Field(min_length=1)
    parser_ids: list[str] = Field(min_length=1)
    field: str = ""
    canonical_form: str = ""


class DreamDiscoveryResponse(RegistryModel):
    findings: list[DreamFinding] = Field(default_factory=list)
    summary: str = Field(min_length=1)
