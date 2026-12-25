"""Factory strategies for the shared Semantic RequirementClient."""

from types import SimpleNamespace

from factory_projection_fixtures import normalization_for
from taxonomy_agent.domain.models.factory import FactoryRecordMetadata
from taxonomy_agent.domain.models.requirements import SemanticRequirement
from taxonomy_agent.engine.factory import apply_factory
from taxonomy_agent.engine.mapping import same_value
from taxonomy_agent.services.factory_requirements import discover_semantic_input, replay_requirement, research_requirement

from test_factory import make_record, make_snapshot, normalized_rule, origin_fields


def metadata(record) -> FactoryRecordMetadata:
    return FactoryRecordMetadata(
        record_id=record.record_id,
        tenant_id=record.tenant_id,
        received_timestamp=record.received_timestamp,
        raw_reference=record.raw_reference,
    )


def requirement_for(record) -> SemanticRequirement:
    return SemanticRequirement(
        parser_id=record.observation.parser.parser_id,
        capabilities=[{
            "semantic_capability": "origin_v1.origin_ip",
            "expected_contract": {"type": "ip", "source_capture": "$.observer_ip"},
            "evidence": [{"raw": record.observation.raw_evidence, "value": "192.0.2.10"}],
        }],
        factory_record=metadata(record),
        base_parser_release=7,
        base_normalization_release=11,
        base_taxonomy_release=3,
        parser_release=7,
        normalization_release=11,
        normalization_field="observer_ip",
        checkpoint={
            "upstream_readback": {
                "capabilities": [{"capability": "origin_v1.origin_ip", "field": "observer_ip"}],
            },
        },
    )


def test_factory_discovery_uses_exact_module_evidence_for_same_raw():
    snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    record = make_record({
        "event_kind": ("string", "backup_job"),
        "observer_name": ("string", "Edge.Example.COM."),
    })
    execution = apply_factory(snapshot, record)
    assert execution.errors == ["factory_module_incomplete:origin_v1:origin_ip"]
    factory = SimpleNamespace(
        map_normalized_detailed=lambda *args, **kwargs: (record, execution),
        load_active=lambda: snapshot,
    )

    discovered = discover_semantic_input(
        factory,
        normalization_for(record),
        factory_record=metadata(record),
        parser_release=7,
        normalization_release=11,
    )

    assert discovered["ok"] is True, discovered
    assert discovered["taxonomy_release"] == snapshot.version
    assert {item["semantic_capability"] for item in discovered["capabilities"]} == {"origin_v1.origin_ip"}
    for item in discovered["capabilities"]:
        assert item["evidence"][0]["raw"] == record.observation.raw_evidence
        if item["expected_contract"].get("source_capture") is None:
            assert "source_value" not in item["evidence"][0]


def test_requirement_value_comparison_is_recursive_and_type_strict():
    assert same_value({"nested": [True]}, {"nested": [1]}) is False
    assert same_value({"nested": [1]}, {"nested": [1]}) is True


def test_factory_replay_requires_normalized_lineage_not_only_value_presence():
    snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    current = requirement_for(record)
    execution = apply_factory(snapshot, record)
    factory = SimpleNamespace(
        normalization_service=SimpleNamespace(normalize=lambda *args: normalization_for(record)),
        build_input=lambda *args, **kwargs: record,
        map=lambda input_record: execution,
        load_active=lambda: snapshot,
    )

    replayed = replay_requirement(current, snapshot.version, factory)

    assert replayed["ok"] is True, replayed
    assert replayed["readback"]["cases"][0]["field"] == "observer_ip"
    without_lineage = execution.model_copy(update={
        "result": execution.result.model_copy(update={
            "lineage": [item for item in execution.result.lineage if item.normalized_field != "observer_ip"],
        }),
    })
    factory.map = lambda input_record: without_lineage
    rejected = replay_requirement(current, snapshot.version, factory)
    assert rejected["ok"] is False and rejected["error"] == "requirement_replay_failed"


def test_factory_research_uses_actual_upstream_release_and_record_metadata():
    snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    current = requirement_for(record).model_copy(update={
        "checkpoint": {"upstream_readback": {"payload": "bulk_checkpoint_marker"}},
        "readback_evidence": {"payload": "bulk_readback_marker"},
    })
    calls = {}

    def runner(normalization, **kwargs):
        calls.update(kwargs)
        return {
            "ok": True,
            "case": {"case_id": "case-1"},
            "research_id": 4,
            "draft": {"draft_id": "draft-1"},
            "publish": {"version": snapshot.version},
        }

    factory = SimpleNamespace(
        normalization_service=SimpleNamespace(
            normalize=lambda *args: normalization_for(record),
            parser_snapshot=SimpleNamespace(version=7),
            snapshot=SimpleNamespace(version=11),
        ),
        load_active=lambda: snapshot,
    )

    researched = research_requirement(factory, current, runner=runner)

    assert researched["ok"] is True and researched["taxonomy_release"] == snapshot.version
    assert researched["case_id"] == "case-1" and researched["research_id"] == 4
    assert calls["record_id"] == record.record_id
    assert calls["parser_release"] == 7 and calls["normalization_release"] == 11
    assert "shared semantic requirement" in calls["task"]
    assert current.requirement_id in calls["task"]
    assert current.primary_capability in calls["task"]
    assert "bulk_checkpoint_marker" not in calls["task"]
    assert "bulk_readback_marker" not in calls["task"]

    stale = current.model_copy(update={"parser_release": 0, "normalization_release": 0})
    rejected = research_requirement(factory, stale, runner=runner)
    assert rejected["error"] == "requirement_release_mismatch"
    assert rejected["actual"] == {"parser_release": 7, "normalization_release": 11}
