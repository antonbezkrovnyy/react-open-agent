"""Public domain model exports."""

from taxonomy_agent.domain.models.errors import ERROR_CATALOG, ErrorSpec, explain_error
from taxonomy_agent.domain.models.mapping import (
    MappingCondition,
    MappingDefinition,
    MappingEvidenceCase,
    MappingProvenance,
    MappingResult,
    MappingRule,
    ObservationBuildResult,
    ObservedNormalizedField,
    ParserMetadata,
    TaxonomyObservation,
    UnusedCapture,
)
from taxonomy_agent.domain.models.search import TaxonomyDocument, TaxonomyDocumentKind
from taxonomy_agent.domain.models.taxonomy import TaxonomyCategory, TaxonomyField, TaxonomySnapshot, TaxonomyValue

__all__ = [
    "ERROR_CATALOG",
    "ErrorSpec",
    "MappingCondition",
    "MappingDefinition",
    "MappingEvidenceCase",
    "MappingProvenance",
    "MappingResult",
    "MappingRule",
    "ObservationBuildResult",
    "ObservedNormalizedField",
    "ParserMetadata",
    "TaxonomyObservation",
    "UnusedCapture",
    "TaxonomyCategory",
    "TaxonomyDocument",
    "TaxonomyDocumentKind",
    "TaxonomyField",
    "TaxonomySnapshot",
    "TaxonomyValue",
    "explain_error",
]
