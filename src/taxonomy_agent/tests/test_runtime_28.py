"""Explicit MP SIEM 28.0 runtime selection with unchanged legacy default."""

import pytest

from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.services.runtime import RuntimeMpTaxonomy
from test_runtime import real_normalization_service
from conftest import PARSER_ID, expected_cisco_event


pytestmark = [pytest.mark.mp, pytest.mark.reference_mp_siem_28_0]


def candidate_28(candidate: TaxonomySnapshot) -> TaxonomySnapshot:
    return candidate.model_copy(update={
        "taxonomy": "mp_siem_28.0",
        "mappings": [candidate.mappings[0].model_copy(update={"taxonomy": "mp_siem_28.0"})],
        "content_hash": "",
    }).identified()


def test_selected_28_runtime_searches_publishes_and_maps_full_reference(
    replay_data,
    field_metadata,
    candidate,
    monkeypatch,
    tmp_path,
):
    normalization = real_normalization_service(replay_data, field_metadata)
    service = RuntimeMpTaxonomy(normalization, taxonomy="mp_siem_28.0", semantic_mode="lexical")

    seed = service.load_active()
    assert seed.taxonomy == "mp_siem_28.0"
    assert seed.version == 0
    assert len(seed.fields) == 301
    assert len(seed.values) == 311
    assert len(seed.categories) == 311
    assert service.document_count == 923
    found = service.search_ordinary("datafield20", kind="field", limit=1000)
    assert any(item["id"] == "field:datafield20" for item in found["items"])
    assert len(service.search_taxonomy("", limit=1000)["items"]) == 923
    inspection = service.inspect_normalization(PARSER_ID, replay_data["raw"])
    assert inspection["ok"] is True
    assert inspection["taxonomy"] == "mp_siem_28.0"
    assert inspection["negative_evidence"] == ["not a cisco event"]

    saved = service.save_draft(candidate_28(candidate), normalization_release=1)
    published = service.publish_draft(saved["draft_id"])
    assert published["ok"] is True, published
    result = service.map_raw(PARSER_ID, replay_data["raw"])
    assert result.ok is True, result.errors
    assert result.event == expected_cisco_event()
    assert service.load_active().taxonomy == "mp_siem_28.0"

    legacy = RuntimeMpTaxonomy(normalization, taxonomy="mp_siem_8.0", semantic_mode="lexical")
    with pytest.raises(ValueError, match="taxonomy_reference_scope_mismatch"):
        legacy.load_active()


def test_mp_inspection_exposes_exact_parser_formula_metadata():
    from normalization_agent.domain.models.mp_parser import MpParserSnapshot
    from normalization_agent.domain.models.registry import (
        FieldDefinition,
        NormalizationDefinition,
        NormalizationSnapshot,
        Rule,
    )
    from normalization_agent.services.runtime import RuntimeNormalization

    raw = "exact MP raw"
    formula_sha256 = "a" * 64
    parser = MpParserSnapshot.from_observation(
        parser_id="cisco.asa",
        family="cisco.asa",
        formula_sha256=formula_sha256,
        raw=raw,
        observation={"msgid": "cisco.asa.106100", "time": "2023-02-12T13:00:30.000Z"},
        description="Parser-owned ASA description",
        negative_evidence=["parser-owned negative"],
        formula="TEXT = 'ASA'",
    )
    normalization = NormalizationSnapshot(
        normalization_fields=[
            FieldDefinition(name="event_code", type="string", description="Vendor message code"),
            FieldDefinition(name="event_time", type="timestamp", description="Event timestamp"),
        ],
        normalization_profiles=[NormalizationDefinition(
            parser_id="cisco.asa",
            parser_release=0,
            parser_schema_version=formula_sha256,
            rules=[
                Rule(name="event_code", field="event_code", source="capture:$.msgid"),
                Rule(name="event_time", field="event_time", source="capture:$.time"),
            ],
            required_fields=["event_code", "event_time"],
            evidence=[{
                "raw": raw,
                "expected": {
                    "event_code": "cisco.asa.106100",
                    "event_time": "2023-02-12T13:00:30.000Z",
                },
            }],
        )],
    ).identified()
    service = RuntimeMpTaxonomy(
        RuntimeNormalization(parser, normalization),
        taxonomy="mp_siem_28.0",
        semantic_mode="lexical",
    )
    inspection = service.inspect_normalization("cisco.asa", raw)
    assert inspection["ok"] is True, inspection["errors"]
    assert inspection["parser"]["description"] == "Parser-owned ASA description"
    assert inspection["parser"]["formula"] == "TEXT = 'ASA'"
    assert inspection["parser"]["formula_sha256"] == formula_sha256
    assert inspection["negative_evidence"] == ["parser-owned negative"]


def test_explicit_legacy_reference_and_required_mp_selection(tmp_path, monkeypatch, normalization_service):
    with pytest.raises(TypeError):
        RuntimeMpTaxonomy(normalization_service, semantic_mode="lexical")
    service = RuntimeMpTaxonomy(normalization_service, taxonomy="mp_siem_8.0", semantic_mode="lexical")
    assert service.taxonomy == "mp_siem_8.0"
    assert service.document_count == 666
    assert service.load_active().taxonomy == "mp_siem_8.0"
    with pytest.raises(ValueError, match="taxonomy_reference_scope_mismatch"):
        RuntimeMpTaxonomy(normalization_service, taxonomy="mp_siem_27.0")
