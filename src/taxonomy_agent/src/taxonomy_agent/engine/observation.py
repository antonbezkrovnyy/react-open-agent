"""Build the rich taxonomy observation without inferring missing metadata."""

from collections.abc import Iterable

from normalization_agent.domain.models.registry import FieldDefinition, NormalizationResult
from taxonomy_agent.domain.models.mapping import (
    ObservationBuildResult,
    ObservedNormalizedField,
    ParserMetadata,
    TaxonomyObservation,
    UnusedCapture,
)


def build_observation(
    result: NormalizationResult,
    *,
    parser_description: str,
    family: str,
    parser_release: int,
    normalization_release: int,
    field_metadata: Iterable[FieldDefinition],
    unused_capture_reasons: dict[str, str] | None = None,
) -> ObservationBuildResult:
    """Join normalized values, trusted field schemas and lineage into one input contract."""
    metadata = {item.name: item for item in field_metadata}
    lineage = {item.field: item for item in result.lineage}
    errors: list[str] = []
    if not parser_description.strip():
        errors.append("missing_parser_description")
    observed: list[ObservedNormalizedField] = []
    for name in sorted(result.normalized):
        definition = metadata.get(name)
        if definition is None:
            errors.append(f"missing_normalized_metadata:{name}")
            continue
        provenance = lineage.get(name)
        if provenance is None:
            errors.append(f"missing_normalized_lineage:{name}")
            continue
        observed.append(ObservedNormalizedField(
            name=name,
            type=definition.type,
            description=definition.description,
            value=result.normalized[name],
            allowed_values=definition.allowed_values,
            lineage=provenance,
        ))
    if errors:
        return ObservationBuildResult(ok=False, observation=None, errors=errors)
    reasons = unused_capture_reasons or {}
    observation = TaxonomyObservation(
        event_description=parser_description,
        parser=ParserMetadata(
            parser_id=result.parser_id,
            family=family,
            parser_release=parser_release,
            normalization_release=normalization_release,
        ),
        normalized=observed,
        unused_captures=[
            UnusedCapture(name=name, value=result.unused_captures[name], reason=reasons.get(name))
            for name in sorted(result.unused_captures)
        ],
        context=result.context,
        raw_evidence=result.raw,
    )
    return ObservationBuildResult(ok=True, observation=observation, errors=[])
