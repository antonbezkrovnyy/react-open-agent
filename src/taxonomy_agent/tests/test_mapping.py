from collections.abc import Callable

import pytest

from taxonomy_agent.domain.models.mapping import (
    MappingCondition,
    MappingDefinition,
    TaxonomyObservation,
)
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.engine.mapping import apply_mapping, validate_event, validate_mapping

from conftest import expected_cisco_event


pytestmark = pytest.mark.reference_mp_siem_8_0


def test_current_cisco_first_hit_produces_valid_mp_event_and_lineage(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    result = apply_mapping(definition, taxonomy, observation)
    assert result.ok, result.errors
    assert result.errors == []
    assert result.event == expected_cisco_event()
    event = result.event
    assert event["time"] == "2023-02-12T10:00:30Z"  # +03:00 converted to UTC
    assert event["action"] == "deny"
    assert event["importance"] == "medium"
    assert event["category.generic"] == "Accounting"
    assert event["category.high"] == "Network Accounting"
    assert event["category.low"] == "Firewall Rules Usage"
    assert event["subject"] == "rule"
    assert event["subject.name"] == "CSM_FW_ACL_"
    assert event["src.ip"] == "182.67.171.242"
    assert event["src.port"] == 14015
    assert event["dst.ip"] == "215.75.79.189"
    assert event["dst.port"] == 22
    assert event["event_src.ip"] == "10.11.200.67"
    assert "event_src.hostname" not in event
    assert event["msgid"] == "106100" and type(event["msgid"]) is str
    assert event["count.packets"] == 1 and type(event["count.packets"]) is int
    assert result.unmapped_normalized == ["event_message", "event_outcome", "event_severity_name"]
    assert {item.field for item in result.lineage} == set(event)
    identifier = next(item for item in result.lineage if item.field == "id")
    assert identifier.source_kind == "constant"
    assert identifier.constant == "mp_cisco_asa_syslog_acl_verdict"
    action = next(item for item in result.lineage if item.field == "action")
    assert action.normalized_field == "event_action"
    assert action.source_value == "deny"
    assert action.value_map_key == "deny"
    assert action.value_map == {"deny": "deny", "allow": "allow"}
    assert action.normalized_lineage is not None
    assert action.normalized_lineage.rule == "event_action_deny_from_message_verb"
    assert validate_event(event, taxonomy) == []
    assert validate_mapping(definition, taxonomy, [item.name for item in observation.normalized]) == []


def test_repeated_mapping_is_deterministic(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    first = apply_mapping(definition, taxonomy, observation)
    second = apply_mapping(definition, taxonomy, observation)
    assert first.model_dump(mode="json") == second.model_dump(mode="json")


def test_host_condition_selects_ip_or_hostname_and_skips_composite(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
    replace_normalized: Callable[[TaxonomyObservation, str, object], TaxonomyObservation],
):
    hostname = apply_mapping(definition, taxonomy, replace_normalized(observation, "observer_hostname", "asa-fw01"))
    assert hostname.ok, hostname.errors
    assert hostname.event["event_src.hostname"] == "asa-fw01"
    assert "event_src.ip" not in hostname.event
    ip = apply_mapping(definition, taxonomy, replace_normalized(observation, "observer_hostname", "2001:db8::1"))
    assert ip.ok, ip.errors
    assert ip.event["event_src.ip"] == "2001:db8::1"
    assert "event_src.hostname" not in ip.event
    for invalid in ("J0061fw01-P/Internet", "bad host", "192.0.2.1/24"):
        skipped = apply_mapping(definition, taxonomy, replace_normalized(observation, "observer_hostname", invalid))
        assert skipped.ok, skipped.errors
        assert "event_src.ip" not in skipped.event
        assert "event_src.hostname" not in skipped.event


def test_missing_required_mapping_is_an_error_without_fake_default(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    candidate = definition.model_copy(update={"mappings": [rule for rule in definition.mappings if rule.target != "status"]})
    result = apply_mapping(candidate, taxonomy, observation)
    assert result.ok is False
    assert "missing_required_field:status" in result.errors
    assert "status" not in result.event


def test_unknown_and_automatic_targets_are_forbidden(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    from conftest import constant_rule

    candidate = definition.model_copy(update={"mappings": [
        *definition.mappings,
        constant_rule("not.a.field", "x"),
        constant_rule("uuid", "123e4567-e89b-12d3-a456-426655440000"),
    ]})
    result = apply_mapping(candidate, taxonomy, observation)
    assert result.ok is False
    assert "unknown_taxonomy_field:not.a.field" in result.errors
    assert "automatic_field_forbidden:uuid" in result.errors
    assert "not.a.field" not in result.event
    assert "uuid" not in result.event


def test_invalid_enum_and_category_hierarchy(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    event = apply_mapping(definition, taxonomy, observation).event
    event.update({"action": "block", "category.high": "User Accounting"})
    errors = validate_event(event, taxonomy)
    assert "invalid_enum:action:block" in errors
    assert "invalid_category_hierarchy:Accounting/User Accounting/Firewall Rules Usage" in errors


def test_unmapped_normalized_rejection_and_explicit_reason(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    template = next(item for item in observation.normalized if item.name == "event_message")
    extra = template.model_copy(update={"name": "unexplained", "value": "x"})
    candidate_input = observation.model_copy(update={"normalized": [*observation.normalized, extra]})
    result = apply_mapping(definition, taxonomy, candidate_input)
    assert result.ok is False
    assert "unmapped_normalized:unexplained" in result.errors
    assert "unexplained" in result.unmapped_normalized
    explained = definition.model_copy(update={"unused_normalized_reasons": {
        **definition.unused_normalized_reasons,
        "unexplained": "Explicitly retained only in the normalized contract.",
    }})
    accepted = apply_mapping(explained, taxonomy, candidate_input)
    assert accepted.ok, accepted.errors
    assert "unexplained" in accepted.unmapped_normalized


def test_naive_time_requires_explicit_timezone_and_aware_time_is_converted(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
    replace_normalized: Callable[[TaxonomyObservation, str, object], TaxonomyObservation],
):
    naive = replace_normalized(observation, "event_timestamp", "2023-02-12T13:00:30")
    rejected = apply_mapping(definition, taxonomy, naive)
    assert "naive_datetime_requires_timezone:time" in rejected.errors
    assert "missing_required_field:time" in rejected.errors
    mappings = [rule.model_copy(update={"timezone": "UTC"}) if rule.target == "time" else rule for rule in definition.mappings]
    accepted = apply_mapping(definition.model_copy(update={"mappings": mappings}), taxonomy, naive)
    assert accepted.ok, accepted.errors
    assert accepted.event["time"] == "2023-02-12T13:00:30Z"


def test_invalid_datetime_timezone_condition_and_value_map_are_typed_errors(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
    replace_normalized: Callable[[TaxonomyObservation, str, object], TaxonomyObservation],
):
    invalid_date = apply_mapping(
        definition,
        taxonomy,
        replace_normalized(observation, "event_timestamp", "not-a-date"),
    )
    assert "invalid_datetime:time" in invalid_date.errors
    bad_zone = definition.model_copy(update={"mappings": [
        rule.model_copy(update={"timezone": "Not/AZone"}) if rule.target == "time" else rule
        for rule in definition.mappings
    ]})
    assert "invalid_mapping_timezone:time:Not/AZone" in apply_mapping(bad_zone, taxonomy, observation).errors
    bad_condition = definition.model_copy(update={"mappings": [
        rule.model_copy(update={"condition": MappingCondition(format="unknown")})
        if rule.target == "event_src.ip" else rule
        for rule in definition.mappings
    ]})
    assert "unsupported_condition_format:unknown" in apply_mapping(bad_condition, taxonomy, observation).errors
    severity = apply_mapping(definition, taxonomy, replace_normalized(observation, "event_severity", 8))
    assert "unmapped_value:importance:8" in severity.errors


def test_identity_release_and_taxonomy_mismatches(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    other_parser = observation.model_copy(update={"parser": observation.parser.model_copy(update={"parser_id": "other.parser"})})
    assert "parser_id_mismatch:expected=cisco.106100.first_hit.asa_host:actual=other.parser" in apply_mapping(
        definition, taxonomy, other_parser
    ).errors
    other_release = observation.model_copy(update={"parser": observation.parser.model_copy(update={"normalization_release": 2})})
    assert "normalization_release_mismatch:expected=1:actual=2" in apply_mapping(definition, taxonomy, other_release).errors
    other_taxonomy = taxonomy.model_copy(update={"taxonomy": "other"})
    assert "taxonomy_mismatch:expected=mp_siem_8.0:actual=other" in apply_mapping(definition, other_taxonomy, observation).errors


def test_evidence_comparison_is_exact_and_type_strict(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
):
    evidence = definition.evidence[0]
    wrong = evidence.model_copy(update={"expected_event": {**evidence.expected_event, "msgid": 106100}})
    candidate = definition.model_copy(update={"evidence": [wrong]})
    assert "mapping_evidence_mismatch:0" in validate_mapping(candidate, taxonomy)


def test_full_normalized_contract_coverage_and_guideline_order_validation(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    missing = definition.model_copy(update={"mappings": [rule for rule in definition.mappings if rule.source != "source_ip"]})
    errors = validate_mapping(missing, taxonomy, [item.name for item in observation.normalized])
    assert "unmapped_normalized:source_ip" in errors
    reordered = definition.model_copy(update={"mappings": [definition.mappings[-1], *definition.mappings[:-1]]})
    assert "mapping_order_violation:time" in validate_mapping(reordered, taxonomy)
