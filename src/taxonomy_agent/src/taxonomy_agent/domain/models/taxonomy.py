"""Taxonomy registry entities and content-addressed snapshots."""

from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import RegistryModel, canonical_hash
from taxonomy_agent.domain.models.mapping import MappingDefinition


class TaxonomyField(RegistryModel):
    """One flat MP SIEM event field and its schema constraints."""

    name: str = Field(min_length=1, description="Flat MP SIEM field name; dots are literal key characters")
    field_type: str = Field(min_length=1, description="MP SIEM type name, for example String, Number or IPAddress")
    required: bool = Field(description="Whether the normalization rule must produce a nonempty value")
    automatic: bool = Field(description="Whether MP SIEM fills the field automatically and mapping must not write it")
    description: str = Field(description="Human-readable semantics of the field from the taxonomy reference")


class TaxonomyValue(RegistryModel):
    """One allowed value of an MP SIEM Enum field."""

    field: str = Field(min_length=1, description="Name of the Enum field owning this value")
    value: str = Field(min_length=1, description="Exact case-sensitive allowed Enum value")
    description: str = Field(description="Human-readable meaning of the Enum value")


class TaxonomyCategory(RegistryModel):
    """One row of the official three-level event category hierarchy."""

    generic: str = Field(min_length=1, description="Top-level category.generic value")
    high: str = Field(min_length=1, description="Second-level category.high value within generic")
    low: str = Field(default="", description="Optional category.low value; empty means no lower level is defined")
    description: str = Field(description="Human-readable description of this hierarchy row")


class TaxonomySnapshot(RegistryModel):
    """A complete taxonomy release whose hash identifies content, not release numbering."""

    version: int = Field(default=0, ge=0, description="Monotonic registry release number; excluded from content identity")
    taxonomy: str = Field(min_length=1, description="Taxonomy identifier, for example mp_siem_8.0")
    fields: list[TaxonomyField] = Field(default_factory=list, description="All event fields, including optional and automatic fields")
    values: list[TaxonomyValue] = Field(default_factory=list, description="All allowed values for all Enum fields")
    categories: list[TaxonomyCategory] = Field(default_factory=list, description="All valid event category hierarchy rows")
    mappings: list[MappingDefinition] = Field(
        default_factory=list,
        description="Consumed normalized-to-taxonomy mappings pinned to parser and normalization releases",
    )
    content_hash: str = Field(default="", description="Canonical SHA-256 content identity filled by identified()")

    @model_validator(mode="after")
    def check_snapshot(self) -> "TaxonomySnapshot":
        field_names = [item.name for item in self.fields]
        if len(field_names) != len(set(field_names)):
            raise ValueError("taxonomy field names must be unique")
        value_keys = [(item.field, item.value) for item in self.values]
        if len(value_keys) != len(set(value_keys)):
            raise ValueError("taxonomy enum values must be unique per field")
        category_keys = [(item.generic, item.high, item.low) for item in self.categories]
        if len(category_keys) != len(set(category_keys)):
            raise ValueError("taxonomy category rows must be unique")
        mapping_keys = [(item.parser_id, item.normalization_release) for item in self.mappings]
        if len(mapping_keys) != len(set(mapping_keys)):
            raise ValueError("taxonomy mappings must be unique per parser and normalization release")
        if self.content_hash and self.content_hash != self.compute_content_hash():
            raise ValueError("taxonomy_content_hash_mismatch")
        return self

    def compute_content_hash(self) -> str:
        """Return canonical content SHA-256 independent of collection order."""
        fields = sorted(
            (item.model_dump(mode="json") for item in self.fields),
            key=lambda item: item["name"],
        )
        values = sorted(
            (item.model_dump(mode="json") for item in self.values),
            key=lambda item: (item["field"], item["value"]),
        )
        categories = sorted(
            (item.model_dump(mode="json") for item in self.categories),
            key=lambda item: (item["generic"], item["high"], item["low"]),
        )
        mappings = sorted(
            (item.model_dump(mode="json") for item in self.mappings),
            key=lambda item: (item["parser_id"], item["normalization_release"], canonical_hash(item)),
        )
        return canonical_hash({
            "taxonomy": self.taxonomy,
            "fields": fields,
            "values": values,
            "categories": categories,
            "mappings": mappings,
        })

    def identified(self) -> "TaxonomySnapshot":
        """Return a copy carrying the canonical content hash."""
        return self.model_copy(update={"content_hash": self.compute_content_hash()})
