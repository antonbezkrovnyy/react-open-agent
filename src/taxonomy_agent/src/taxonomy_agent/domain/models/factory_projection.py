"""Logical lazy projection identities and typed module-search results."""

from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from parser_agent.domain.models.primitives import RegistryModel
from taxonomy_agent.domain.models.factory import NonBlank


class FactoryProjectionFile(RegistryModel):
    """One ready logical generation; physical location and catalog credentials remain service-owned."""

    generation_id: str = Field(description="Deterministic generation identity derived from exact source coverage")
    kind: Literal["parquet", "iceberg"] = Field(
        default="parquet",
        description="Physical projection backend selected for this generation",
    )
    file_id: str = Field(description="Logical Parquet file identity; equal to source_set_hash in the immutable layout")
    tenant_id: UUID | NonBlank = Field(description="Tenant boundary for catalog and ClickHouse reads")
    module_name: str = Field(description="Declarative Factory module projected by this generation")
    factory_release: int = Field(ge=1, description="Exact Factory release required for source selection and search")
    factory_content_hash: str = Field(description="Exact Factory Registry content identity")
    module_content_hash: str = Field(description="Exact FactoryModuleDefinition content identity")
    schema_content_hash: str = Field(description="Registry-derived Arrow schema and metadata identity")
    source_set_hash: str = Field(description="Ordered eligible record-ID/archive-content-hash set identity")
    physical_sha256: str = Field(description="Validated Parquet bytes hash or canonical Iceberg snapshot-content fingerprint")
    iceberg_table: str = Field(default="", description="Logical Iceberg table identifier when kind is iceberg")
    snapshot_id: int | None = Field(default=None, description="Pinned Iceberg snapshot used for exact generation reads")
    bytes: int = Field(ge=0, description="Physical Parquet file or Iceberg snapshot data-file byte size")
    row_count: int = Field(ge=0, description="Exact logical projection row count")
    received_start: AwareDatetime = Field(description="Inclusive received_timestamp coverage boundary")
    received_before: AwareDatetime = Field(description="Exclusive received_timestamp coverage boundary")


class FactoryModuleSearchResult(RegistryModel):
    """Typed module-search DTO with logical identities and no physical paths or DSNs."""

    ok: bool = Field(description="True only when ready rows or a proven empty result is returned")
    status: Literal["ready", "empty", "materialization_required", "stale", "materialization_failed"] = Field(
        description="Current coverage or materialization outcome",
    )
    tenant_id: UUID | NonBlank = Field(description="Tenant predicate applied to archive, catalog and ClickHouse")
    module_name: str = Field(description="Factory module selected by the caller")
    factory_release: int = Field(ge=1, description="Exact non-union Factory release used for the query")
    factory_content_hash: str = Field(default="", description="Exact Factory Registry content identity when available")
    module_content_hash: str = Field(default="", description="Exact module definition identity when available")
    schema_content_hash: str = Field(default="", description="Exact Arrow schema identity when available")
    source_set_hash: str = Field(default="", description="Current ordered source coverage identity when available")
    generation_id: str = Field(default="", description="Selected logical generation identity when available")
    physical_sha256: str = Field(default="", description="Validated physical generation fingerprint when ready")
    source_row_count: int = Field(default=0, ge=0, description="Rows in the exact source coverage, not a cross-release union")
    records: list[dict[str, object]] = Field(
        default_factory=list,
        description="Typed common keys and declared module fields from exact ready projection coverage",
    )
    materialized: bool = Field(default=False, description="Whether this request wrote a new projection generation")
    errors: list[str] = Field(default_factory=list, description="Sanitized catalogued search or materialization errors")
