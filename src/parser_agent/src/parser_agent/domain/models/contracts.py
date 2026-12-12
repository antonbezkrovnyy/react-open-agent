from typing import Literal

from pydantic import Field

from .registry import ParserDefinition
from .primitives import RegistryModel, canonical_hash


class ParserOutputField(RegistryModel):
    """Поле контракта выхода парсера."""

    name: str = Field(description="Имя поля")
    type: str = Field(description="Тип поля")
    required: bool = Field(description="Обязательность")
    nullable: bool = Field(description="Может быть null")
    coverage: float = Field(ge=0, le=1, description="Доля evidence-кейсов, покрывших поле")


class ParserOutputContract(RegistryModel):
    """Производный контракт: что парсер реально выдаёт (считается по ParserDefinition)."""

    parser_id: str = Field(description="Парсер")
    family: str = Field(description="Семья")
    parser_release: int = Field(ge=0, description="Номер релиза")
    schema_version: str = Field(description="Хэш схемы (от полей парсера)")
    outcomes: list[Literal["parsed", "rejected"]] = Field(description="Возможные исходы")
    evidence: int = Field(ge=0, description="Количество evidence-кейсов")
    fields: list[ParserOutputField] = Field(description="Поля контракта")


def parser_output_contract(parser: ParserDefinition, parser_release: int) -> ParserOutputContract:
    schema_version = canonical_hash({
        "parser_id": parser.parser_id,
        "layers": [layer.model_dump(mode="json") for layer in parser.layers],
        "applicability": [condition.model_dump(mode="json") for condition in parser.applicability],
        "required_fields": parser.required_fields,
        "record_schema": [field.model_dump(mode="json") for field in parser.record_schema],
    })
    required = set(parser.required_fields)
    fields = []
    for field in parser.record_schema:
        present = sum(
            field.name in case.expected and case.expected[field.name] is not None
            for case in parser.evidence
        )
        fields.append(ParserOutputField(
            name=field.name,
            type=field.type,
            required=field.name in required,
            nullable=any(field.name in case.expected and case.expected[field.name] is None for case in parser.evidence),
            coverage=present / len(parser.evidence) if parser.evidence else 0.0,
        ))
    return ParserOutputContract(
        parser_id=parser.parser_id,
        family=parser.family,
        parser_release=parser_release,
        schema_version=schema_version,
        outcomes=["parsed", "rejected"],
        evidence=len(parser.evidence),
        fields=fields,
    )
