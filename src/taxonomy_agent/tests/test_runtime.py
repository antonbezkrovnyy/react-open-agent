from copy import deepcopy
import json

import pytest

from normalization_agent.domain.models.registry import (
    EvidenceCase,
    FieldDefinition,
    NormalizationDefinition,
    NormalizationSnapshot,
    Rule,
)
from normalization_agent.services.runtime import RuntimeNormalization
from parser_agent.domain.models.contracts import parser_output_contract
from parser_agent.domain.models.registry import Composite, FieldSpec, Literal, ParserDefinition, make_layer
from parser_agent.engine import build_snapshot
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.services.mp.runtime import RuntimeMpTaxonomy

from conftest import PARSER_DESCRIPTION, PARSER_ID, expected_cisco_event


pytestmark = [pytest.mark.mp, pytest.mark.reference_mp_siem_8_0]


def real_normalization_service(replay_data: dict, field_metadata: list[FieldDefinition], version: int = 1):
    raw = replay_data["raw"]
    parser = ParserDefinition(
        parser_id=PARSER_ID,
        family="cisco.106100",
        layers=[make_layer(id="root", composite="CISCO_FIRST_HIT")],
        required_fields=["message"],
        record_schema=[FieldSpec(name="message", source="$.message", description="Complete proven Cisco event")],
        evidence=[{"raw": raw, "expected": {"message": raw}}],
        negative_evidence=["not a cisco event"],
        description=PARSER_DESCRIPTION,
    )
    parser_snapshot = build_snapshot(
        literals=[Literal(
            name="CISCO_RAW",
            values=[raw],
            negative_examples=["not a cisco event"],
            description="Current Cisco first-hit fixture",
        )],
        composites=[Composite(
            name="CISCO_FIRST_HIT",
            pattern="%{CISCO_RAW:message}",
            positive_examples=[raw],
            negative_examples=["not a cisco event"],
            description="Complete current Cisco fixture",
        )],
        parsers=[parser],
        family_descriptions={"cisco.106100": "Cisco ASA 106100 first-hit fixture"},
        enrich=False,
    ).model_copy(update={"version": version})
    actual_parser = parser_snapshot.parsers[0]
    normalized = replay_data["normalized"]
    profile = NormalizationDefinition(
        parser_id=PARSER_ID,
        parser_release=version,
        parser_schema_version=parser_output_contract(actual_parser, version).schema_version,
        rules=[
            Rule(
                name=f"{name}_fixture",
                field=name,
                source=f"const:{json.dumps(value, ensure_ascii=False, separators=(',', ':'))}",
            )
            for name, value in sorted(normalized.items())
        ],
        required_fields=sorted(normalized),
        allowed_fields=sorted(normalized),
        evidence=[EvidenceCase(raw=raw, expected=normalized)],
        negative_evidence=["not a cisco event"],
    )
    snapshot = NormalizationSnapshot(
        version=version,
        normalization_fields=field_metadata,
        normalization_profiles=[profile],
    )
    return RuntimeNormalization(parser_snapshot, snapshot)


@pytest.mark.cross_agent
@pytest.mark.baseline
def test_real_normalization_observation_and_active_mapping_produce_mp_event(
    replay_data: dict,
    field_metadata: list[FieldDefinition],
    candidate: TaxonomySnapshot,
    monkeypatch,
    tmp_path,
):
    normalization = real_normalization_service(replay_data, field_metadata)
    service = RuntimeMpTaxonomy(normalization, taxonomy="mp_siem_8.0", semantic_mode="lexical")

    direct = normalization.normalize(PARSER_ID, replay_data["raw"])
    assert direct["ok"] is True, direct["errors"]
    assert direct["normalized"] == replay_data["normalized"]
    missing = service.map_raw(PARSER_ID, replay_data["raw"])
    assert missing.ok is False
    assert missing.errors == [f"taxonomy_mapping_not_found:{PARSER_ID}:1"]

    saved = service.save_draft(candidate, normalization_release=1)
    published = service.publish_draft(saved["draft_id"])
    assert published["ok"] is True, published
    result = service.map_raw(PARSER_ID, replay_data["raw"])
    assert result.ok is True, result.errors
    assert result.event == expected_cisco_event()
    assert {item.field for item in result.lineage} == set(result.event)
    action = next(item for item in result.lineage if item.field == "action")
    assert action.normalized_field == "event_action"
    assert action.normalized_lineage is not None
    assert action.normalized_lineage.rule == "event_action_fixture"

    supplied = service.map_normalized(direct, parser_release=1, normalization_release=1)
    assert supplied == result
    wrong_parser = service.map_normalized(direct, parser_release=2, normalization_release=1)
    assert wrong_parser.errors == ["parser_release_mismatch:expected=1:actual=2"]
    assert wrong_parser.errors[0].startswith("parser_release_mismatch")
    wrong_normalization = service.map_normalized(direct, parser_release=1, normalization_release=2)
    assert wrong_normalization.errors == ["normalization_release_mismatch:expected=1:actual=2"]
    assert wrong_normalization.errors[0].startswith("normalization_release_mismatch")

    stale_normalization = real_normalization_service(replay_data, field_metadata, version=2)
    stale = RuntimeMpTaxonomy(stale_normalization, taxonomy="mp_siem_8.0", semantic_mode="lexical").map_raw(PARSER_ID, replay_data["raw"])
    assert stale.ok is False
    assert stale.errors == ["stale_normalization_release:expected=1:actual=2"]


def test_semantic_discovery_uses_only_exact_historical_raw_evidence(
    replay_data: dict,
    field_metadata: list[FieldDefinition],
    candidate: TaxonomySnapshot,
    monkeypatch,
    tmp_path,
):
    normalization = real_normalization_service(replay_data, field_metadata)
    service = RuntimeMpTaxonomy(normalization, taxonomy="mp_siem_8.0", semantic_mode="lexical")
    saved = service.save_draft(candidate, normalization_release=1)
    assert service.publish_draft(saved["draft_id"])["ok"] is True

    complete = normalization.normalize(PARSER_ID, replay_data["raw"])
    missing = deepcopy(complete)
    for field in ("event_timestamp", "event_action"):
        missing["normalized"].pop(field)
    discovered = service.discover_semantic_input(missing, parser_release=1, normalization_release=1)
    assert discovered["ok"] is True, discovered
    capabilities = {
        item["semantic_capability"]: item
        for item in discovered["capabilities"]
    }
    assert set(capabilities) == {"event_timestamp", "event_action"}
    for field, capability in capabilities.items():
        assert capability["expected_contract"]["type"] == (
            "timestamp" if field == "event_timestamp" else "string"
        )
        expected_evidence = {
            "raw": replay_data["raw"],
            "value": replay_data["normalized"][field],
            "context": complete["context"],
        }
        if capability["expected_contract"].get("source_capture") is not None:
            expected_evidence["source_value"] = replay_data["normalized"][field]
        else:
            assert "source_value" not in capability["evidence"][0]
        assert capability["evidence"] == [expected_evidence]

    invalid = deepcopy(complete)
    invalid["normalized"]["event_timestamp"] = "not-a-date"
    rejected = service.discover_semantic_input(invalid, parser_release=1, normalization_release=1)
    assert rejected["error"] == "taxonomy_semantic_input_not_proven"
    assert rejected["capabilities"] == []


def test_semantic_discovery_rejects_mapping_repair_and_unproven_raw(
    replay_data: dict,
    field_metadata: list[FieldDefinition],
    candidate: TaxonomySnapshot,
    monkeypatch,
    tmp_path,
):
    normalization = real_normalization_service(replay_data, field_metadata)
    service = RuntimeMpTaxonomy(normalization, taxonomy="mp_siem_8.0", semantic_mode="lexical")
    definition = candidate.mappings[0]
    without_action = definition.model_copy(update={
        "mappings": [rule for rule in definition.mappings if rule.target != "action"],
    })
    broken = candidate.model_copy(update={"mappings": [without_action], "content_hash": ""}).identified()
    monkeypatch.setattr(service, "load_active", lambda: broken)
    direct = normalization.normalize(PARSER_ID, replay_data["raw"])
    rejected = service.discover_semantic_input(direct, parser_release=1, normalization_release=1)
    assert rejected["error"] == "taxonomy_semantic_input_not_proven"

    historical_input = definition.evidence[0].input.model_copy(update={"raw_evidence": "another raw"})
    historical_case = definition.evidence[0].model_copy(update={"input": historical_input})
    other_raw_definition = definition.model_copy(update={"evidence": [historical_case]})
    other_raw = candidate.model_copy(update={"mappings": [other_raw_definition], "content_hash": ""}).identified()
    monkeypatch.setattr(service, "load_active", lambda: other_raw)
    missing = deepcopy(direct)
    missing["normalized"].pop("event_timestamp")
    unproven = service.discover_semantic_input(missing, parser_release=1, normalization_release=1)
    assert unproven["error"] == "taxonomy_semantic_input_not_proven"
    assert unproven["capabilities"] == []


def test_refresh_normalization_release_rebases_only_identical_evidence(
    replay_data: dict,
    field_metadata: list[FieldDefinition],
    candidate: TaxonomySnapshot,
    monkeypatch,
    tmp_path,
):
    normalization = real_normalization_service(replay_data, field_metadata)
    service = RuntimeMpTaxonomy(normalization, taxonomy="mp_siem_8.0", semantic_mode="lexical")
    saved = service.save_draft(candidate, normalization_release=1)
    assert service.publish_draft(saved["draft_id"])["ok"] is True

    service.normalization_service = real_normalization_service(replay_data, field_metadata, version=2)
    refreshed = service.refresh_normalization_release()
    assert refreshed["ok"] is True, refreshed
    assert refreshed["status"] == "rebased"
    assert refreshed["version"] == 2
    result = service.map_raw(PARSER_ID, replay_data["raw"])
    assert result.ok is True, result.errors
    assert result.event == expected_cisco_event()

    changed = deepcopy(replay_data)
    changed["normalized"]["source_ip"] = "203.0.113.1"
    service.normalization_service = real_normalization_service(changed, field_metadata, version=3)
    rejected = service.refresh_normalization_release()
    assert rejected["ok"] is False
    assert rejected["error"] == "taxonomy_maintenance_failed"
    assert service.load_active().version == 2


def test_runtime_rejects_not_ok_normalization_without_inventing_errors(
    replay_data: dict,
    field_metadata: list[FieldDefinition],
    monkeypatch,
):
    normalization = real_normalization_service(replay_data, field_metadata)
    direct = normalization.normalize(PARSER_ID, replay_data["raw"])
    direct["ok"] = False
    direct["errors"] = []
    monkeypatch.setattr(normalization, "normalize", lambda *args: direct)
    service = RuntimeMpTaxonomy(normalization, taxonomy="mp_siem_8.0", semantic_mode="lexical")
    result = service.map_raw(PARSER_ID, replay_data["raw"])
    assert result.ok is False
    assert result.errors == ["normalization_failed"]
    inspection = service.inspect_normalization(PARSER_ID, replay_data["raw"])
    assert inspection["ok"] is False
    assert inspection["error"] == "taxonomy_observation_failed"
    assert inspection["errors"] == ["normalization_failed"]
