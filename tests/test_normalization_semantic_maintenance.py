from normalization.runtime import run_transform
from normalization.schemas import (
    FieldDefinition,
    MappingRule,
    NormalizationContext,
    NormalizationEvidence,
    NormalizationProfile,
    NormalizationSnapshot,
    TransformDefinition,
)
from normalization.semantic_maintenance import (
    compact_semantic_structures,
    research_semantic_candidates,
    semantic_candidates,
    semantic_replay_equivalence,
)
from normalization.workbench import normalization_work
from parser_registry.domain.contracts import parser_output_contract
from tests.test_normalization import runtime_snapshot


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
        rules = [*profile.rules, MappingRule(name="protocol_value", field="network_protocol", kind="constant", source=value)]
        expected = {**profile.evidence[0].expected, "network_protocol": value}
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


def test_dream_finds_protocol_drift_and_research_canonicalizes_all_profiles():
    parser_snapshot, snapshot = drift_snapshots()
    candidates = semantic_candidates(parser_snapshot, snapshot)
    drift = next(item for item in candidates if item["kind"] == "semantic_value_drift")
    assert drift["field"] == "network_protocol"
    assert drift["parser_ids"] == ["test.auth", "test.other", "test.third"]

    def researcher(task, raw, parser_id, work, parser_snapshot, normalization_snapshot, context):
        work = normalization_work(normalization_snapshot, parser_id)
        profile = work["normalization_profiles"][0]
        profile["rules"] = [
            {**rule, "source": rule["source"].lower()} if rule["name"] == "protocol_value" else rule
            for rule in profile["rules"]
        ]
        profile["evidence"] = [{
            **case,
            "expected": {**case["expected"], "network_protocol": case["expected"]["network_protocol"].lower()},
        } for case in profile["evidence"]]
        return {"ok": True, "work": work, "model_metrics": {"model_calls": 1, "input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}

    after, report = research_semantic_candidates(parser_snapshot, snapshot, candidates, researcher=researcher, journal=False)
    assert report["ok"] is True
    assert report["total_tokens"] == 6
    replay = semantic_replay_equivalence(parser_snapshot, snapshot, after)
    assert replay["ok"] is True, replay
    assert semantic_candidates(parser_snapshot, after) == []


def temporal_snapshot():
    from tests.test_layers import dag_snapshot
    parser_snapshot = dag_snapshot()
    parser = parser_snapshot.parsers[0]
    raw = '{"event":{"payload":"denied"},"meta":{"format":"text"},"year":"2023","month":"Feb","day":"12","time":"13:21:55"}'
    profile = NormalizationProfile(
        parser_id=parser.parser_id,
        parser_release=parser_snapshot.version,
        parser_schema_version=parser_output_contract(parser, parser_snapshot.version).schema_version,
        rules=[MappingRule(name="event_value", field="event", kind="capture", source="$.event/payload")],
        evidence=[NormalizationEvidence(raw=raw, expected={"event": "denied"})],
    )
    snapshot = NormalizationSnapshot(
        normalization_fields=[FieldDefinition(name="event", type="string", description="Observed event")],
        normalization_profiles=[profile],
    )
    return parser_snapshot, snapshot


def test_dream_finds_temporal_gap_and_research_publishes_absolute_timestamp():
    parser_snapshot, snapshot = temporal_snapshot()
    candidates = semantic_candidates(parser_snapshot, snapshot)
    assert len(candidates) == 1
    assert candidates[0]["kind"] == "missing_event_timestamp"
    assert candidates[0]["transform"] == "timestamp_parts_v1"

    def researcher(task, raw, parser_id, work, parser_snapshot, normalization_snapshot, context):
        transform = TransformDefinition(
            name="timestamp_parts",
            description="Combines temporal captures",
            input_type="json",
            output_type="timestamp",
            implementation="timestamp_parts_v1",
            positive_examples=[{
                "input": {"year": "2023", "month": "Feb", "day": "12", "time": "13:21:55"},
                "expected": "2023-02-12T13:21:55+03:00",
                "context": context,
            }],
            negative_examples=[{
                "input": {"year": "2023", "month": "Feb", "day": "12", "time": "13:21:55"},
                "error": "missing_context:timezone",
            }],
        )
        work["normalization_fields"].append(FieldDefinition(
            name="event_timestamp",
            type="timestamp",
            description="Absolute event timestamp",
        ).model_dump(mode="json"))
        work["transforms"].append(transform.model_dump(mode="json"))
        profile = work["normalization_profiles"][0]
        profile["rules"].append(MappingRule(
            name="event_timestamp_parts",
            field="event_timestamp",
            kind="computed",
            source=None,
            sources={"year": "$.year", "month": "$.month", "day": "$.day", "time": "$.time"},
            transform=transform.name,
        ).model_dump(mode="json"))
        profile["evidence"] = [{
            **case,
            "context": context,
            "expected": {
                **case["expected"],
                "event_timestamp": run_transform(
                    transform,
                    {"year": "2023", "month": "Feb", "day": "12", "time": "13:21:55"},
                    NormalizationContext.model_validate(context),
                ),
            },
        } for case in profile["evidence"]]
        return {"ok": True, "work": work, "model_metrics": {}}

    after, report = research_semantic_candidates(parser_snapshot, snapshot, candidates, researcher=researcher, journal=False)
    assert report["ok"] is True
    replay = semantic_replay_equivalence(parser_snapshot, snapshot, after, require_timestamps=True)
    assert replay["ok"] is True, replay
    assert semantic_candidates(parser_snapshot, after) == []


def test_semantic_research_is_journaled_with_dream_evidence(postgres_registry):
    from normalization.research import get_research, list_evidence, list_research
    parser_snapshot, snapshot = drift_snapshots()
    candidates = semantic_candidates(parser_snapshot, snapshot)

    def researcher(task, raw, parser_id, work, parser_snapshot, normalization_snapshot, context):
        work = normalization_work(normalization_snapshot, parser_id)
        profile = work["normalization_profiles"][0]
        profile["rules"] = [
            {**rule, "source": rule["source"].lower()} if rule["name"] == "protocol_value" else rule
            for rule in profile["rules"]
        ]
        profile["evidence"] = [{
            **case,
            "expected": {**case["expected"], "network_protocol": case["expected"]["network_protocol"].lower()},
        } for case in profile["evidence"]]
        return {"ok": True, "work": work, "validation": {"ok": True}, "model_metrics": {}}

    after, report = research_semantic_candidates(parser_snapshot, snapshot, candidates, researcher=researcher)
    assert report["ok"] is True
    assert len(report["results"]) == 3
    stored = get_research(report["results"][0]["research_id"])
    assert stored["status"] == "completed"
    evidence = next(item for item in list_evidence(parser_id="test.auth") if item["source"] == "dream")
    assert evidence["evidence_id"] == stored["evidence_id"]
    before_reuse = len(list_research(limit=1000))
    _, repeated = research_semantic_candidates(parser_snapshot, snapshot, candidates, researcher=researcher)
    assert all(item["reused"] for item in repeated["results"])
    assert repeated["model_calls"] == 0
    assert repeated["total_tokens"] == 0
    assert len(list_research(limit=1000)) == before_reuse


def test_default_context_is_forwarded_to_non_temporal_research():
    parser_snapshot, snapshot = drift_snapshots()
    candidates = [next(item for item in semantic_candidates(parser_snapshot, snapshot) if item["kind"] == "semantic_value_drift")]
    seen = []

    def researcher(task, raw, parser_id, work, parser_snapshot, normalization_snapshot, context):
        seen.append(context)
        work = normalization_work(normalization_snapshot, parser_id)
        profile = work["normalization_profiles"][0]
        profile["rules"] = [
            {**rule, "source": rule["source"].lower()} if rule["name"] == "protocol_value" else rule
            for rule in profile["rules"]
        ]
        profile["evidence"] = [{
            **case,
            "expected": {**case["expected"], "network_protocol": case["expected"]["network_protocol"].lower()},
        } for case in profile["evidence"]]
        return {"ok": True, "work": work, "validation": {"ok": True}, "model_metrics": {}}

    context = {"timezone": "Europe/Moscow", "timestamp_rollover": "past", "metadata": {}}
    _, report = research_semantic_candidates(
        parser_snapshot,
        snapshot,
        candidates,
        researcher=researcher,
        journal=False,
        default_context=context,
    )
    assert report["ok"] is True
    assert seen == [context, context, context]


def test_semantic_compaction_canonicalizes_without_per_profile_model_calls():
    parser_snapshot, snapshot = drift_snapshots()
    candidates = semantic_candidates(parser_snapshot, snapshot)
    after, report = compact_semantic_structures(parser_snapshot, snapshot, candidates)
    assert report["status"] == "compacted"
    assert report["canonical_fields"] == ["network_protocol"]
    replay = semantic_replay_equivalence(parser_snapshot, snapshot, after)
    assert replay["ok"] is True, replay
    assert semantic_candidates(parser_snapshot, after) == []


def test_semantic_compaction_adds_one_shared_timestamp_transform():
    parser_snapshot, snapshot = temporal_snapshot()
    candidates = semantic_candidates(parser_snapshot, snapshot)
    after, report = compact_semantic_structures(parser_snapshot, snapshot, candidates)
    assert report["timestamp_profiles"] == 1
    assert len(after.transforms) == 1
    assert after.transforms[0].implementation == "timestamp_parts_v1"
    replay = semantic_replay_equivalence(parser_snapshot, snapshot, after, require_timestamps=True)
    assert replay["ok"] is True, replay
    assert semantic_candidates(parser_snapshot, after) == []


def test_shared_rules_are_extracted_into_one_component_with_replay():
    from normalization.runtime import validate_normalization
    from normalization.semantic_maintenance import extract_shared_components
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


def test_temporal_feedback_resolves_when_timestamp_lives_in_component(postgres_registry):
    from normalization.dream import process_feedback
    from normalization.feedback import report_feedback
    from normalization.semantic_maintenance import extract_shared_components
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


def test_repeated_dream_with_active_timestamp_is_noop(postgres_registry):
    from normalization.dream import run_dream
    from normalization.storage import load_active
    from tests.test_normalization_dream_apply import FakeLocalizationModel
    parser_snapshot, snapshot = temporal_snapshot()
    model = FakeLocalizationModel()
    first = run_dream(parser_snapshot, snapshot, apply=True, localization_model=model)
    assert first["application"]["ok"] is True, first["application"]
    active = load_active()
    repeated = run_dream(parser_snapshot, active, apply=True, localization_model=model)
    assert repeated["application"]["ok"] is True, repeated["application"]
    assert repeated["application"]["publication"]["status"] == "unchanged"
    assert repeated["application"]["discovery"]["status"] == "skipped_no_semantic_signal"
