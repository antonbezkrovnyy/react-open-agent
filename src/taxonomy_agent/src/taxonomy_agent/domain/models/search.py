"""Stable documents used by ordinary and semantic taxonomy search."""

from typing import Literal

from pydantic import Field

from parser_agent.domain.models.primitives import RegistryModel


TaxonomyDocumentKind = Literal["field", "value", "category"]


class TaxonomyDocument(RegistryModel):
    """One searchable representation of a field, Enum value or category row."""

    id: str = Field(min_length=1, description="Stable kind-prefixed identifier unique across the complete registry")
    kind: TaxonomyDocumentKind = Field(description="Registry entity kind: field, value or category")
    name: str = Field(min_length=1, description="Searchable display name; category names contain their full hierarchy")
    description: str = Field(description="Original reference description included in lexical and semantic matching")
    description_en: str = Field(min_length=1, description="Curated or deterministic English description for bilingual search")
    aliases: list[str] = Field(min_length=1, description="English and canonical aliases included in exact, lexical and semantic matching")
    metadata: dict[str, object] = Field(description="Typed source attributes needed to inspect and filter the document")
    text: str = Field(min_length=1, description="Canonical text passed to lexical scoring and the embedding provider")
    content_hash: str = Field(min_length=64, max_length=64, description="SHA-256 of the canonical document text")
