from types import SimpleNamespace

from normalization_agent.domain.models.registry import (
    EvidenceCase,
    FieldDefinition,
    LookupDefinition,
    NormalizationContext,
    NormalizationDefinition,
    NormalizationSnapshot,
    Rule,
)
from normalization_agent.services.maintenance import (
    compact_semantic_structures,
    extract_shared_components,
    semantic_candidates,
    semantic_replay_equivalence,
)
from parser_agent.domain.models.contracts import parser_output_contract
from tests.test_normalization import runtime_snapshot


CONTEXT = NormalizationContext(reference_time="2026-12-04T12:00:00+03:00", timezone="Europe/Moscow")


def drift_snapshots():
    parser_snapshot, snapshot = runtime_snapshot()
    second = parser_snapshot.parsers[0].model_copy(update={"parser_id": "test.other"})
    third = parser_snapshot.parsers[0].model_copy(update={"parser_id": "test.third"})
    parser_snapshot = parser_snapshot.model_copy(update={"parsers": [parser_snapshot.parsers[0], second, third]})
    field = FieldDefinition(name="network_protocol", type="string", description="Canonical transport protocol")
    profiles = []
    for parser_id, value in (("test.auth", "tcp"), ("test.other", "TCP"), ("test.third", "udp")):
        profile = snapshot.normalization_profiles[0]
        parser = next(item for item in parser_snapshot.parsers if item.parser_id == parser_id)
        rules = [*profile.rules, Rule(name="protocol_value", field="network_protocol", source=f"const:{value}")]
        expected = {**profile.evidence[0].expected, "parser_id": parser_id, "network_protocol": value}
        profiles.append(profile.model_copy(update={
            "parser_id": parser_id,
            "parser_schema_version": parser_output_contract(parser, parser_snapshot.version).schema_version,
            "rules": rules,
            "allowed_fields": [*profile.allowed_fields, "network_protocol"],
            "evidence": [profile.evidence[0].model_copy(update={"expected": expected})],
        }))
    return parser_snapshot, snapshot.model_copy(update={
        "normalization_fields": [*snapshot.normalization_fields, field],
        "normalization_profiles": profiles,
    })


def temporal_snapshot():
    from tests.parser_support import dag_snapshot
    parser_snapshot = dag_snapshot()
    parser = parser_snapshot.parsers[0]
    raw = '{"event":{"payload":"denied"},"meta":{"format":"text"},"year":"2023","month":"Feb","day":"12","time":"13:21:55"}'
    profile = NormalizationDefinition(
        parser_id=parser.parser_id,
        parser_release=parser_snapshot.version,
        parser_schema_version=parser_output_contract(parser, parser_snapshot.version).schema_version,
        rules=[Rule(name="event_value", field="event", source="capture:$.event/payload")],
        evidence=[EvidenceCase(raw=raw, context=CONTEXT, expected={"event": "denied"})],
    )
    snapshot = NormalizationSnapshot(
        normalization_fields=[FieldDefinition(name="event", type="string", description="Observed event")],
        normalization_profiles=[profile],
    )
    return parser_snapshot, snapshot


def test_semantic_compaction_canonicalizes_without_per_profile_model_calls(postgres_registry):
    parser_snapshot, snapshot = drift_snapshots()
    candidates = semantic_candidates(parser_snapshot, snapshot)
    after, report = compact_semantic_structures(parser_snapshot, snapshot, candidates)
    assert report["status"] == "compacted"
    assert report["canonical_fields"] == ["network_protocol"]
    replay = semantic_replay_equivalence(parser_snapshot, snapshot, after, canonical_fields={"network_protocol"})
    assert replay["ok"] is True, replay
    assert replay["checks"] == 3
    assert semantic_candidates(parser_snapshot, after) == []


def test_replay_does_not_invent_a_default_canonical_field(postgres_registry):
    parser_snapshot, snapshot = drift_snapshots()
    base = snapshot.normalization_profiles[0]
    profile = base.model_copy(update={
        "rules": [
            *[rule for rule in base.rules if rule.name != "protocol_value"],
            Rule(name="protocol_value", field="network_protocol", source="const:TCP"),
        ],
        "evidence": [base.evidence[0].model_copy(update={
            "expected": {**base.evidence[0].expected, "network_protocol": "TCP"},
        })],
    })
    snapshot = snapshot.model_copy(update={"normalization_profiles": [profile]})
    assert semantic_candidates(parser_snapshot, snapshot) == []
    replay = semantic_replay_equivalence(parser_snapshot, snapshot, snapshot, canonical_fields=set())
    assert replay == {"ok": True, "checks": 1, "issues": []}


def test_temporal_compaction_is_deterministic_and_preserves_context(postgres_registry):
    parser_snapshot, snapshot = temporal_snapshot()
    first = semantic_candidates(parser_snapshot, snapshot)
    second = semantic_candidates(parser_snapshot, snapshot)
    assert first == second
    assert "context" not in first[0]
    after, report = compact_semantic_structures(parser_snapshot, snapshot, first)
    assert report["timestamp_profiles"] == 1
    assert len(after.transforms) == 1
    assert after.transforms[0].implementation == "timestamp_parts_v1"
    assert after.normalization_profiles[0].evidence[0].context == CONTEXT
    replay = semantic_replay_equivalence(parser_snapshot, snapshot, after, require_timestamps=True)
    assert replay["ok"] is True, replay
    assert semantic_candidates(parser_snapshot, after) == []


def test_temporal_compaction_uses_context_defaults():
    parser_snapshot, snapshot = temporal_snapshot()
    profile = snapshot.normalization_profiles[0]
    profile = profile.model_copy(update={
        "evidence": [profile.evidence[0].model_copy(update={"context": NormalizationContext()})],
    })
    snapshot = snapshot.model_copy(update={"normalization_profiles": [profile]})
    candidates = semantic_candidates(parser_snapshot, snapshot)
    assert "context_error" not in candidates[0]
    after, report = compact_semantic_structures(parser_snapshot, snapshot, candidates)
    assert report["ok"] is True
    assert after.normalization_profiles[0].evidence[0].context == NormalizationContext()
    assert after.normalization_profiles[0].evidence[0].expected["event_timestamp"] == "2023-02-12T13:21:55+03:00"


def test_replay_includes_stored_evidence(postgres_registry):
    from normalization_agent.services.research import capture_evidence
    parser_snapshot, snapshot = temporal_snapshot()
    parser_id = snapshot.normalization_profiles[0].parser_id
    raw = '{"event":{"payload":"permitted"},"meta":{"format":"text"},"year":"2023","month":"Feb","day":"13","time":"13:21:55"}'
    captured = capture_evidence(parser_snapshot, parser_id, raw, context=CONTEXT)
    assert captured["ok"] is True
    after, _ = compact_semantic_structures(
        parser_snapshot,
        snapshot,
        semantic_candidates(parser_snapshot, snapshot),
    )
    replay = semantic_replay_equivalence(parser_snapshot, snapshot, after, require_timestamps=True)
    assert replay["ok"] is True, replay
    assert replay["checks"] == 2


def test_shared_rules_are_extracted_into_one_component_with_replay(postgres_registry):
    from normalization_agent.engine.validate import validate_normalization
    parser_snapshot, snapshot = runtime_snapshot()
    second = parser_snapshot.parsers[0].model_copy(update={"parser_id": "test.other"})
    parser_snapshot = parser_snapshot.model_copy(update={"parsers": [parser_snapshot.parsers[0], second]})
    profile = snapshot.normalization_profiles[0]
    second_profile = profile.model_copy(update={
        "parser_id": "test.other",
        "parser_schema_version": parser_output_contract(second, parser_snapshot.version).schema_version,
        "evidence": [profile.evidence[0].model_copy(update={
            "expected": {**profile.evidence[0].expected, "parser_id": "test.other"},
        })],
    })
    snapshot = snapshot.model_copy(update={"normalization_profiles": [profile, second_profile]})
    after, report = extract_shared_components(snapshot)
    assert report["extracted"] == 1
    assert report["bindings"] == 2
    assert len(after.normalization_components) == 1
    assert all(len(profile.components) == 1 for profile in after.normalization_profiles)
    assert all(profile.rules == [] for profile in after.normalization_profiles)
    assert len(after.normalization_components[0].rules) == 5
    replay = semantic_replay_equivalence(parser_snapshot, snapshot, after)
    assert replay["ok"] is True, replay
    assert validate_normalization(parser_snapshot, after) == []


def test_shared_rules_reuse_an_existing_component_definition():
    parser_snapshot, snapshot = runtime_snapshot()
    second = parser_snapshot.parsers[0].model_copy(update={"parser_id": "test.other"})
    parser_snapshot = parser_snapshot.model_copy(update={"parsers": [parser_snapshot.parsers[0], second]})
    profile = snapshot.normalization_profiles[0]
    second_profile = profile.model_copy(update={
        "parser_id": "test.other",
        "parser_schema_version": parser_output_contract(second, parser_snapshot.version).schema_version,
        "evidence": [profile.evidence[0].model_copy(update={
            "expected": {**profile.evidence[0].expected, "parser_id": "test.other"},
        })],
    })
    snapshot = snapshot.model_copy(update={"normalization_profiles": [profile, second_profile]})
    expected, _ = extract_shared_components(snapshot)
    unbound = expected.model_copy(update={
        "normalization_profiles": [profile, second_profile],
    })
    actual, report = extract_shared_components(unbound)
    assert report == {"status": "compacted", "extracted": 0, "bindings": 2}
    assert actual.content_hash() == expected.content_hash()


def test_temporal_feedback_resolves_when_timestamp_lives_in_component(postgres_registry):
    from normalization_agent.services.dream import process_feedback
    from normalization_agent.storage.feedback import report_feedback
    parser_snapshot, snapshot = temporal_snapshot()
    second = parser_snapshot.parsers[0].model_copy(update={"parser_id": "test.other"})
    parser_snapshot = parser_snapshot.model_copy(update={"parsers": [parser_snapshot.parsers[0], second]})
    second_profile = snapshot.normalization_profiles[0].model_copy(update={
        "parser_id": "test.other",
        "parser_schema_version": parser_output_contract(second, parser_snapshot.version).schema_version,
    })
    snapshot = snapshot.model_copy(update={
        "normalization_profiles": [snapshot.normalization_profiles[0], second_profile],
    })
    after, _ = compact_semantic_structures(
        parser_snapshot,
        snapshot,
        semantic_candidates(parser_snapshot, snapshot),
    )
    after, _ = extract_shared_components(after)
    assert after.normalization_profiles[0].components
    saved = report_feedback("unsupported_transform", "timestamp transform is missing")
    assert process_feedback(parser_snapshot, after)["resolved"] == [saved["id"]]


def test_extraction_feedback_resolves_from_parser_succeeded_readback(postgres_registry, monkeypatch):
    from normalization_agent.services.dream import process_feedback
    from normalization_agent.storage.feedback import report_feedback
    from parser_agent.services.runtime import runtime

    saved = report_feedback(
        "extraction_requirement",
        "capture required",
        details={"requirement_id": "requirement-1"},
    )
    monkeypatch.setattr(
        runtime,
        "get_extraction_requirement",
        lambda requirement_id: {
            "requirement_id": requirement_id,
            "status": "succeeded",
            "parser_release": 7,
        },
    )

    assert process_feedback(SimpleNamespace(version=7))["resolved"] == [saved["id"]]


def test_semantic_replay_error_emitters(postgres_registry):
    parser_snapshot, snapshot = runtime_snapshot()
    profile = snapshot.normalization_profiles[0]

    invalid_before = snapshot.model_copy(update={
        "normalization_fields": [
            field.model_copy(update={"type": "integer"}) if field.name == "event" else field
            for field in snapshot.normalization_fields
        ],
    })
    failed = semantic_replay_equivalence(parser_snapshot, invalid_before, snapshot)
    assert [issue["error"] for issue in failed["issues"]] == ["semantic_replay_failed"]

    lookup = LookupDefinition(
        name="event_words",
        description="Event words with an identity mapping",
        entries={"Accepted": "Accepted"},
    )
    lookup_profile = profile.model_copy(update={
        "rules": [
            rule.model_copy(update={"source": "lookup:event_words:$.event"})
            if rule.name == "event_direct" else rule
            for rule in profile.rules
        ],
    })
    lookup_after = snapshot.model_copy(update={
        "lookups": [*snapshot.lookups, lookup],
        "normalization_profiles": [lookup_profile],
    })
    lineage = semantic_replay_equivalence(parser_snapshot, snapshot, lookup_after)
    assert [issue["error"] for issue in lineage["issues"]] == ["unexpected_lineage_change"]

    changed_profile = profile.model_copy(update={
        "rules": [
            rule.model_copy(update={"source": "const:Changed"}) if rule.name == "event_direct" else rule
            for rule in profile.rules
        ],
    })
    changed_after = snapshot.model_copy(update={"normalization_profiles": [changed_profile]})
    changed = semantic_replay_equivalence(parser_snapshot, snapshot, changed_after)
    assert {issue["error"] for issue in changed["issues"]} == {
        "unexpected_normalized_change",
        "unexpected_lineage_change",
    }

    timestamp_profile = profile.model_copy(update={
        "rules": [
            *profile.rules,
            Rule(
                name="event_timestamp_value",
                field="event_timestamp",
                source="const:2026-01-01T00:00:00",
            ),
        ],
        "allowed_fields": [*profile.allowed_fields, "event_timestamp"],
    })
    timestamp_after = snapshot.model_copy(update={
        "normalization_fields": [
            *snapshot.normalization_fields,
            FieldDefinition(name="event_timestamp", type="string", description="Timestamp requiring ISO validation"),
        ],
        "normalization_profiles": [timestamp_profile],
    })
    invalid_timestamp = semantic_replay_equivalence(
        parser_snapshot,
        snapshot,
        timestamp_after,
        require_timestamps=True,
    )
    assert [issue["error"] for issue in invalid_timestamp["issues"]] == ["invalid_event_timestamp"]



def test_dream_timestamp_context_defaults_publish(postgres_registry):
    from normalization_agent.agent.dream import run_dream
    from normalization_agent.storage.releases import load_active
    from tests.test_normalization_dream_apply import FakeLocalizationModel
    parser_snapshot, snapshot = temporal_snapshot()
    profile = snapshot.normalization_profiles[0]
    profile = profile.model_copy(update={
        "evidence": [profile.evidence[0].model_copy(update={"context": NormalizationContext()})],
    })
    snapshot = snapshot.model_copy(update={"normalization_profiles": [profile]})
    model = FakeLocalizationModel()
    report = run_dream(parser_snapshot, snapshot, apply=True, localization_model=model)
    assert report["application"]["ok"] is True, report["application"]
    assert report["application"]["discovery"]["model_calls"] == 0
    active = load_active()
    assert active.version == 1
    assert active.normalization_profiles[0].evidence[0].expected["event_timestamp"] == "2023-02-12T13:21:55+03:00"


def test_repeated_dream_with_active_timestamp_is_noop(postgres_registry):
    from normalization_agent.agent.dream import run_dream
    from normalization_agent.storage.releases import load_active
    from tests.test_normalization_dream_apply import FakeLocalizationModel
    parser_snapshot, snapshot = temporal_snapshot()
    model = FakeLocalizationModel()
    first = run_dream(parser_snapshot, snapshot, apply=True, localization_model=model)
    assert first["application"]["ok"] is True, first["application"]
    active = load_active()
    repeated = run_dream(parser_snapshot, active, apply=True, localization_model=model)
    assert repeated["application"]["ok"] is True, repeated["application"]
    assert repeated["application"]["publication"]["status"] == "unchanged"
    assert repeated["application"]["discovery"]["status"] == "skipped_no_discovery_requested"
