import pytest
from normalization_agent.domain.models.registry import FieldDefinition, NormalizationResult
from pydantic import ValidationError
from taxonomy_agent.domain.models.mapping import MappingRule, TaxonomyObservation
from taxonomy_agent.engine.observation import build_observation

from conftest import PARSER_DESCRIPTION


def build(
    result: NormalizationResult,
    metadata: list[FieldDefinition],
    description: str = PARSER_DESCRIPTION,
):
    return build_observation(
        result,
        parser_description=description,
        family="cisco.106100",
        parser_release=1,
        normalization_release=1,
        field_metadata=metadata,
        unused_capture_reasons={"leftover": "Documented test reason"},
    )


def test_builder_joins_metadata_values_lineage_context_and_unused_captures(
    normalization_result: NormalizationResult,
    field_metadata: list[FieldDefinition],
):
    normalization_result = normalization_result.model_copy(update={"unused_captures": {"leftover": "abc"}})
    built = build(normalization_result, field_metadata)
    assert built.ok, built.errors
    observation = built.observation
    assert observation is not None
    assert observation.event_description == PARSER_DESCRIPTION
    assert observation.parser.parser_id == "cisco.106100.first_hit.asa_host"
    assert observation.parser.family == "cisco.106100"
    assert observation.parser.parser_release == 1
    assert observation.parser.normalization_release == 1
    assert len(observation.normalized) == len(normalization_result.normalized) == 22
    assert observation.context == normalization_result.context
    assert observation.raw_evidence == normalization_result.raw
    source_ip = next(item for item in observation.normalized if item.name == "source_ip")
    assert source_ip.type == "ip"
    assert source_ip.description
    assert source_ip.value == "182.67.171.242"
    assert source_ip.allowed_values == next(
        item.allowed_values for item in field_metadata if item.name == "source_ip"
    )
    assert source_ip.lineage.rule == "source_ip_from_message_body"
    assert observation.unused_captures[0].name == "leftover"
    assert observation.unused_captures[0].value == "abc"
    assert observation.unused_captures[0].reason == "Documented test reason"


def test_builder_rejects_missing_field_metadata_without_inventing_type_or_description(
    normalization_result: NormalizationResult,
    field_metadata: list[FieldDefinition],
):
    metadata = [item for item in field_metadata if item.name != "source_ip"]
    built = build(normalization_result, metadata)
    assert built.ok is False
    assert built.observation is None
    assert built.errors == ["missing_normalized_metadata:source_ip"]


def test_builder_rejects_missing_lineage(
    normalization_result: NormalizationResult,
    field_metadata: list[FieldDefinition],
):
    result = normalization_result.model_copy(
        update={"lineage": [item for item in normalization_result.lineage if item.field != "event_action"]}
    )
    built = build(result, field_metadata)
    assert built.ok is False
    assert built.observation is None
    assert built.errors == ["missing_normalized_lineage:event_action"]


def test_builder_requires_parser_description(
    normalization_result: NormalizationResult,
    field_metadata: list[FieldDefinition],
):
    built = build(normalization_result, field_metadata, description=" ")
    assert built.errors == ["missing_parser_description"]
    assert built.observation is None


def test_raw_cannot_be_a_mapping_source():
    with pytest.raises(ValidationError, match="normalized source must be a field name"):
        MappingRule(source="$raw", target="msgid", source_kind="normalized_field")


def test_observation_has_no_mapping_path_to_raw(observation: TaxonomyObservation):
    assert observation.raw_evidence.startswith("<132>")
    assert set(observation.model_dump()) == {
        "event_description",
        "parser",
        "normalized",
        "unused_captures",
        "context",
        "raw_evidence",
    }
    with pytest.raises(ValidationError):
        MappingRule(source="raw_evidence", target="datafield1", source_kind="constant")
