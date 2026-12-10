from normalization_registry.dream import consolidation_report
from normalization_registry.schemas import FieldDefinition
from normalization_registry.tests.test_normalization import runtime_snapshot


def test_normalization_dream_finds_only_normalization_candidates():
    parser_snapshot, snapshot = runtime_snapshot()
    event = next(field for field in snapshot.normalization_fields if field.name == "event")
    lookup = snapshot.lookups[0]
    transform = snapshot.transforms[0]
    snapshot = snapshot.model_copy(update={
        "normalization_fields": [
            *snapshot.normalization_fields,
            event.model_copy(update={"name": "event_copy", "aliases": ["shared_alias"]}),
            event.model_copy(update={"name": "unused_event", "aliases": ["shared_alias"]}),
        ],
        "lookups": [
            *snapshot.lookups,
            lookup.model_copy(update={"name": "lookup_copy"}),
            lookup.model_copy(update={"name": "lookup_unused"}),
        ],
        "transforms": [
            *snapshot.transforms,
            transform.model_copy(update={"name": "transform_copy"}),
            transform.model_copy(update={"name": "transform_unused"}),
        ],
        "normalization_profiles": [
            snapshot.normalization_profiles[0].model_copy(update={
                "parser_release": parser_snapshot.version + 1,
                "evidence": [snapshot.normalization_profiles[0].evidence[0].model_copy(update={"expected": {}})],
            }),
        ],
    })
    report = consolidation_report(parser_snapshot, snapshot)
    kinds = {candidate["kind"] for candidate in report["candidates"]}
    assert kinds >= {
        "duplicate_field",
        "unused_field",
        "duplicate_lookup",
        "unused_lookup",
        "duplicate_transform",
        "unused_transform",
        "stale_parser_release",
        "missing_evidence",
        "field_alias_conflict",
        "localization",
    }
    assert all(candidate["candidate_id"].startswith("NDREAM-") for candidate in report["candidates"])
    assert report["read_only"] is True
    assert report["can_apply"] is False
    assert all("parser_id" not in candidate for candidate in report["candidates"])
    stale = next(candidate for candidate in report["candidates"] if candidate["kind"] == "stale_parser_release")
    assert stale["parser_ids"] == ["test.auth"]
    missing = next(candidate for candidate in report["candidates"] if candidate["kind"] == "missing_evidence")
    assert missing["parser_ids"] == ["test.auth"]


def test_normalization_dream_accepts_clean_snapshot():
    parser_snapshot, snapshot = runtime_snapshot()
    snapshot = snapshot.model_copy(update={
        "normalization_fields": [field.model_copy(update={"description": f"Описание поля {field.name}"}) for field in snapshot.normalization_fields],
        "value_sets": [item.model_copy(update={"description": "Описание значений"}) for item in snapshot.value_sets],
        "lookups": [item.model_copy(update={"description": "Описание соответствий"}) for item in snapshot.lookups],
        "transforms": [item.model_copy(update={"description": "Описание преобразования"}) for item in snapshot.transforms],
    })
    report = consolidation_report(parser_snapshot, snapshot)
    assert report["candidates"] == []
    assert report["summary"]["candidates"] == 0


def test_normalization_dream_flags_schema_drift_without_rewriting_profile():
    parser_snapshot, snapshot = runtime_snapshot()
    profile = snapshot.normalization_profiles[0]
    snapshot = snapshot.model_copy(update={
        "normalization_profiles": [profile.model_copy(update={"parser_schema_version": "obsolete"})],
    })
    report = consolidation_report(parser_snapshot, snapshot)
    stale = next(candidate for candidate in report["candidates"] if candidate["kind"] == "stale_parser_schema")
    assert stale["parser_ids"] == ["test.auth"]
    assert snapshot.normalization_profiles[0].parser_schema_version == "obsolete"
    assert report["summary"]["stale_profiles"] == 1


def test_field_alias_cannot_shadow_another_canonical_name():
    from normalization_registry.runtime import validate_normalization

    parser_snapshot, snapshot = runtime_snapshot()
    snapshot = snapshot.model_copy(update={
        "normalization_fields": [
            *snapshot.normalization_fields,
            FieldDefinition(name="account_name", type="string", description="Дополнительное имя", aliases=["event"]),
        ],
    })
    issues = validate_normalization(parser_snapshot, snapshot)
    assert any(issue["error"] == "field_alias_conflict" and issue["name"] == "event" for issue in issues)
    report = consolidation_report(parser_snapshot, snapshot)
    conflict = next(candidate for candidate in report["candidates"] if candidate["kind"] == "field_alias_conflict" and "event" in candidate["entities"])
    assert set(conflict["entities"]) == {"account_name", "event"}


def test_solaris_dream_proposes_component_for_shared_rules_after_localization():
    from normalization_registry.tests.examples.solaris_normalization import build_solaris_normalization_snapshot, solaris_release

    report = consolidation_report(solaris_release(), build_solaris_normalization_snapshot())
    assert not [item for item in report["candidates"] if item["kind"] == "localization"]
    candidate = next(item for item in report["candidates"] if item["kind"] == "component_candidate")
    assert candidate["parser_ids"] == ["solaris.sshd.accepted_publickey", "solaris.sshd.failed_password"]
    assert report["summary"]["component_candidates"] == 1


def test_dream_finds_unused_duplicate_and_stale_components():
    from normalization_registry.schemas import ComponentBinding
    from normalization_registry.tests.test_normalization import reusable_source_component

    parser_snapshot, snapshot = runtime_snapshot()
    component = reusable_source_component()
    duplicate = component.model_copy(update={"name": "network_source_copy"}).identified()
    profile = snapshot.normalization_profiles[0].model_copy(update={
        "rules": [rule for rule in snapshot.normalization_profiles[0].rules if rule.field not in {"source_ip", "source_port"}],
        "components": [ComponentBinding(
            name="network_source",
            component=component.name,
            component_hash="obsolete",
            inputs={"ip": "$.src_ip", "port": "$.src_port"},
        )],
    })
    snapshot = snapshot.model_copy(update={
        "normalization_components": [component, duplicate],
        "normalization_profiles": [profile],
    })
    report = consolidation_report(parser_snapshot, snapshot)
    kinds = {item["kind"] for item in report["candidates"]}
    assert {"unused_component", "duplicate_component", "stale_component"} <= kinds
    unused = next(item for item in report["candidates"] if item["kind"] == "unused_component")
    assert "network_source_copy" in unused["entities"]


def test_dream_executes_each_profile_evidence_once_per_context(monkeypatch):
    from normalization_registry import runtime as normalization_runtime

    parser_snapshot, snapshot = runtime_snapshot()
    expected = consolidation_report(parser_snapshot, snapshot)
    calls = 0
    original = normalization_runtime.execute_parser

    def counted(*args, **kwargs):
        nonlocal calls
        calls += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(normalization_runtime, "execute_parser", counted)
    actual = consolidation_report(parser_snapshot, snapshot)
    assert actual == expected
    assert calls == len(snapshot.normalization_profiles[0].evidence) == 1


def test_missing_capture_becomes_typed_requirement_through_parser_gate(postgres_registry):
    from web.server.normalization_service import NormalizationRegistryService

    parser_snapshot, snapshot = runtime_snapshot()
    profile = snapshot.normalization_profiles[0]
    rules = [rule.model_copy(update={"source": "$.missing"}) if rule.name == "event_direct" else rule for rule in profile.rules]
    snapshot = snapshot.model_copy(update={
        "normalization_profiles": [profile.model_copy(update={"rules": rules})],
    })
    report = consolidation_report(parser_snapshot, snapshot)
    candidate = next(item for item in report["candidates"] if item["kind"] == "extraction_requirement")
    requirement = candidate["requirement"]
    assert requirement["field"] == "missing"
    assert requirement["expected_contract"]["type"] == "string"
    assert requirement["golden_tests"] == [{"raw": "Accepted 22 host1", "expected": {"missing": "Accepted"}}]
    assert requirement["impact"]["consumer"] == "normalization_profile:test.auth:event"

    service = NormalizationRegistryService()
    service._parser_snapshot = parser_snapshot
    service._snapshot = snapshot
    before = parser_snapshot.content_hash()
    result = service.dream_send_to_parser(candidate["candidate_id"])
    assert result["ok"] is True
    assert result["requirement"]["status"] == "evidence_validated"
    assert result["target_agent"] == "parser"
    assert parser_snapshot.content_hash() == before
    incoming = postgres_registry.list_feedback(None, agent="parser", inbox=True)
    assert any(item["details"].get("requirement_id") == result["requirement"]["requirement_id"] for item in incoming)
