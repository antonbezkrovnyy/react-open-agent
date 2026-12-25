from datetime import datetime
from uuid import UUID

import pytest
from normalization_agent.domain.models.registry import FieldType, NormalizationContext, Provenance

from taxonomy_agent.domain.models.factory import (
    FACTORY_CORE_SCHEMA_VERSION,
    FactoryApplicability,
    FactoryCondition,
    FactoryCore,
    FactoryEventType,
    FactoryEventTypeDictionary,
    FactoryInput,
    FactoryMappingDefinition,
    FactoryMappingEvidence,
    FactoryMappingRule,
    FactoryModuleDefinition,
    FactoryModuleField,
    FactoryModuleReuseReview,
    FactoryNegativeModuleEvidence,
    FactoryPositiveModuleEvidence,
    FactoryRegistryDraft,
    FactoryResult,
    FactoryReuseReview,
    FactorySnapshot,
)
from taxonomy_agent.domain.models.errors import ERROR_CATALOG
from taxonomy_agent.domain.models.mapping import ObservedNormalizedField, ParserMetadata, TaxonomyObservation
from taxonomy_agent.services.factory_workbench import FactoryWorkbench
from taxonomy_agent.engine.factory import (
    apply_factory,
    factory_result_matches,
    publish_factory_draft,
    validate_factory_draft,
    validate_factory_snapshot,
)


PARSER_ID = "acme.events"
RECORD_ID = UUID("123e4567-e89b-12d3-a456-426655440000")
RECEIVED = datetime.fromisoformat("2024-01-02T03:04:05+03:00")
RECEIVED_UTC = datetime.fromisoformat("2024-01-02T00:04:05+00:00")
CORE_FIELDS = {
    "record_id",
    "tenant_id",
    "schema_version",
    "received_timestamp",
    "raw_reference",
    "event_timestamp",
    "event_type",
    "event_modules",
    "event_severity",
    "message",
}


def test_optional_allowed_values_preserves_legacy_observation_json():
    legacy = make_record({"event_kind": ("string", "backup_job")}).observation.normalized[0]
    assert "allowed_values" not in legacy.model_dump(mode="json")

    closed = make_record(
        {"event_kind": ("string", "backup_job")},
        allowed_values={"event_kind": ["backup_job"]},
    ).observation.normalized[0]
    assert closed.model_dump(mode="json")["allowed_values"] == ["backup_job"]


def test_applicability_rejects_parser_metadata_as_a_normalized_condition():
    assert "factory_condition_metadata_forbidden" in ERROR_CATALOG
    with pytest.raises(ValueError, match="factory_condition_metadata_forbidden:parser_id"):
        FactoryApplicability(all_of=[FactoryCondition(field="parser_id", equals="acme.events")])
    with pytest.raises(ValueError, match="factory_condition_metadata_forbidden:family"):
        FactoryApplicability(all_of=[FactoryCondition(field="family", equals="acme")])
    scoped = FactoryApplicability(
        parser_ids=["acme.events"], families=["acme"],
        all_of=[FactoryCondition(field="event_source", present=True)],
    )
    assert scoped.parser_ids == ["acme.events"]


def make_record(
    fields: dict[str, tuple[FieldType, object]],
    *,
    raw: str = "untrusted raw evidence",
    allowed_values: dict[str, list[object]] | None = None,
) -> FactoryInput:
    normalized = [
        ObservedNormalizedField(
            name=name,
            type=field_type,
            description=f"Trusted normalized {name}",
            value=value,
            allowed_values=(allowed_values or {}).get(name),
            lineage=Provenance(
                field=name,
                value=value,
                source_kind="capture",
                source_values={name: value},
                rule=f"{name}_normalization_rule",
                evidence=[f"capture:{name}"],
                parser_id=PARSER_ID,
                input_type="string",
                output_type=field_type,
                coercion="none",
            ),
        )
        for name, (field_type, value) in sorted(fields.items())
    ]
    return FactoryInput(
        record_id=RECORD_ID,
        tenant_id="tenant-a",
        received_timestamp=RECEIVED,
        raw_reference="archive://records/123e4567",
        observation=TaxonomyObservation(
            event_description="Generic typed Factory test observation",
            parser=ParserMetadata(parser_id=PARSER_ID, family="acme", parser_release=7, normalization_release=11),
            normalized=normalized,
            unused_captures=[],
            context=NormalizationContext(),
            raw_evidence=raw,
        ),
    )


def make_core(**changes: object) -> FactoryCore:
    values: dict[str, object] = {
        "record_id": RECORD_ID,
        "tenant_id": "tenant-a",
        "schema_version": FACTORY_CORE_SCHEMA_VERSION,
        "event_modules": [],
        "received_timestamp": RECEIVED_UTC,
        "raw_reference": "archive://records/123e4567",
    }
    values.update(changes)
    return FactoryCore.model_validate(values)


def normalized_rule(
    source: str | None,
    target: str,
    *,
    value_map: dict[str, object] | None = None,
    transforms: list[str] | None = None,
) -> FactoryMappingRule:
    return FactoryMappingRule.model_validate({
        "source": source,
        "target": target,
        "source_kind": "normalized_field",
        "value_map": value_map,
        "transforms": transforms or [],
    })


def make_mapping(
    rules: list[FactoryMappingRule] | None = None,
    *,
    evidence: list[FactoryMappingEvidence] | None = None,
) -> FactoryMappingDefinition:
    return FactoryMappingDefinition(
        parser_id=PARSER_ID,
        normalization_release=11,
        mappings=rules or [],
        evidence=evidence or [FactoryMappingEvidence(input=make_record({}), expected_core=make_core())],
    )


def make_event_types() -> FactoryEventTypeDictionary:
    return FactoryEventTypeDictionary(
        version=4,
        values=[
            FactoryEventType(
                value="backup",
                description="Backup job event with proven event-source semantics",
                aliases=["backup_job"],
                module_refs=["origin_v1", "backup"],
            ),
            FactoryEventType(
                value="scheduled_task",
                description="Scheduled task event sharing backup and source evidence",
                aliases=["scheduled"],
                module_refs=["origin_v1", "backup", "process"],
            ),
            FactoryEventType(
                value="application_error",
                description="Application error without proven subject-matter extensions",
                aliases=["app_error"],
            ),
        ],
    )


def origin_fields() -> dict[str, tuple[FieldType, object]]:
    return {
        "observer_name": ("string", "Edge.Example.COM."),
        "observer_ip": ("ip", "192.0.2.10"),
    }


def backup_fields() -> dict[str, tuple[FieldType, object]]:
    return {
        "backup_job": ("string", "nightly-sql"),
        "backup_bytes": ("integer", 120000),
    }


def process_fields() -> dict[str, tuple[FieldType, object]]:
    return {
        "process_name": ("string", "postgres.exe"),
        "process_pid": ("integer", 42),
    }


def origin_module() -> FactoryModuleDefinition:
    positive = {**origin_fields()}
    negative = {**origin_fields(), "record_kind": ("string", "network")}
    return FactoryModuleDefinition(
        name="origin_v1",
        description="Model-authored event-source projection; no schema or runtime branch is owned by code",
        aliases=["event_source"],
        fields=[
            FactoryModuleField(
                name="origin_fqdn",
                type="string",
                description="Normalized source FQDN",
                aliases=["source_fqdn"],
                consumer="Filter records by normalized source FQDN",
            ),
            FactoryModuleField(
                name="origin_ip",
                type="ip",
                description="Observed source IP address",
                aliases=["source_ip"],
                consumer="Filter records by source IP",
            ),
        ],
        applicability=FactoryApplicability(
            all_of=[FactoryCondition(field="observer_name", present=True)],
            none_of=[FactoryCondition(field="record_kind", equals="network")],
        ),
        mappings=[
            normalized_rule("observer_name", "origin_fqdn", transforms=["lowercase", "strip_trailing_dot"]),
            normalized_rule("observer_ip", "origin_ip"),
        ],
        positive_evidence=[FactoryPositiveModuleEvidence(
            input=make_record(positive).observation,
            expected_values={"origin_fqdn": "edge.example.com", "origin_ip": "192.0.2.10"},
        )],
        negative_evidence=[FactoryNegativeModuleEvidence(
            input=make_record(negative).observation,
            reason="Network participant evidence is not event-source evidence",
        )],
    ).identified()


def backup_module() -> FactoryModuleDefinition:
    return FactoryModuleDefinition(
        name="backup",
        description="Backup job attributes",
        fields=[
            FactoryModuleField(
                name="job_name",
                type="string",
                description="Backup job name",
                aliases=["job"],
                consumer="View and filter backup jobs",
            ),
            FactoryModuleField(
                name="bytes_written",
                type="integer",
                description="Bytes written by the backup job",
                aliases=["written_bytes"],
                consumer="Aggregate backup volume",
            ),
        ],
        applicability=FactoryApplicability(all_of=[FactoryCondition(field="backup_job", present=True)]),
        mappings=[
            normalized_rule("backup_job", "job_name"),
            normalized_rule("backup_bytes", "bytes_written"),
        ],
        positive_evidence=[FactoryPositiveModuleEvidence(
            input=make_record(backup_fields()).observation,
            expected_values={"job_name": "nightly-sql", "bytes_written": 120000},
        )],
        negative_evidence=[FactoryNegativeModuleEvidence(
            input=make_record({}).observation,
            reason="No backup job evidence is present",
        )],
    ).identified()


def process_module(name: str = "process") -> FactoryModuleDefinition:
    return FactoryModuleDefinition(
        name=name,
        description="Observed process execution attributes",
        fields=[
            FactoryModuleField(
                name="executable",
                type="string",
                description="Observed executable name",
                aliases=["process_name"],
                consumer="Filter by executable",
            ),
            FactoryModuleField(
                name="pid",
                type="integer",
                description="Observed process identifier",
                aliases=["process_id"],
                consumer="View process identifiers",
            ),
        ],
        applicability=FactoryApplicability(all_of=[FactoryCondition(field="process_name", present=True)]),
        mappings=[
            normalized_rule("process_name", "executable"),
            normalized_rule("process_pid", "pid"),
        ],
        positive_evidence=[FactoryPositiveModuleEvidence(
            input=make_record(process_fields()).observation,
            expected_values={"executable": "postgres.exe", "pid": 42},
        )],
        negative_evidence=[FactoryNegativeModuleEvidence(
            input=make_record({}).observation,
            reason="No process execution evidence is present",
        )],
    ).identified()


def make_snapshot(
    rules: list[FactoryMappingRule] | None = None,
    *,
    mapping: FactoryMappingDefinition | None = None,
    event_types: FactoryEventTypeDictionary | None = None,
    modules: list[FactoryModuleDefinition] | None = None,
    origin: FactoryModuleDefinition | None = None,
) -> FactorySnapshot:
    return FactorySnapshot(
        version=3,
        core_schema_version=FACTORY_CORE_SCHEMA_VERSION,
        event_types=event_types or make_event_types(),
        modules=[origin or origin_module(), *(modules if modules is not None else [backup_module(), process_module()])],
        mappings=[mapping or make_mapping(rules)],
    ).identified()


def make_draft(
    active: FactorySnapshot,
    event_types: FactoryEventTypeDictionary,
    mapping: FactoryMappingDefinition,
    *,
    reuse_reviews: list[FactoryReuseReview] | None = None,
) -> FactoryRegistryDraft:
    candidate = FactorySnapshot(
        version=0,
        core_schema_version=FACTORY_CORE_SCHEMA_VERSION,
        event_types=event_types.model_copy(update={"version": 0}),
        modules=active.modules,
        mappings=[mapping],
    ).identified()
    return FactoryRegistryDraft(
        base_factory_release=active.version,
        base_factory_content_hash=active.content_hash,
        candidate=candidate,
        reuse_reviews=reuse_reviews or [],
    )


def mapping_case(
    fields: dict[str, tuple[FieldType, object]],
    event_types: list[str],
    modules: dict[str, dict[str, object]] | None = None,
) -> FactoryMappingEvidence:
    return FactoryMappingEvidence(
        input=make_record(fields),
        expected_core=make_core(event_type=event_types, event_modules=sorted((modules or {}).keys())),
        expected_modules=modules or {},
    )


def assert_emitted_error(errors: list[str], code: str, expected: str):
    assert expected in errors
    assert code in expected


def test_core_has_exact_ten_fields_empty_unknowns_and_no_origin_container():
    snapshot = make_snapshot()
    execution = apply_factory(snapshot, make_record({}))

    assert execution.ok, execution.errors
    core = execution.result.core
    assert set(FactoryCore.model_fields) == CORE_FIELDS
    assert len(FactoryCore.model_fields) == 10
    assert core.schema_version == FACTORY_CORE_SCHEMA_VERSION
    assert core.event_modules == []
    assert set(FactoryResult.model_fields) == {"core", "applied_modules", "lineage", "releases"}
    assert not hasattr(execution.result, "origin")
    assert snapshot.modules[0].name == "origin_v1"
    assert core.received_timestamp == RECEIVED_UTC
    assert core.event_timestamp is None
    assert core.event_type == []
    assert core.event_severity is None
    assert core.message is None
    assert execution.result.applied_modules == []
    assert validate_factory_snapshot(snapshot) == []
    with pytest.raises(ValueError, match="factory_event_modules_set_invalid"):
        make_core(event_modules=["subject_v1", "origin_v1"])


def test_optional_module_field_preserves_legacy_identity_and_skips_only_absent_value():
    assert origin_module().content_hash == "17754869d84229acbd32f0dad2f20fe333113c4c6677da4973220ea6145499b2"
    optional_origin = origin_module().model_copy(update={
        "fields": [
            field.model_copy(update={"required": False}) if field.name == "origin_ip" else field
            for field in origin_module().fields
        ],
        "content_hash": "",
    }).identified()
    types = make_event_types()
    event_types = types.model_copy(update={
        "values": [
            item.model_copy(update={"module_refs": ["origin_v1"]}) if item.value == "application_error" else item
            for item in types.values
        ],
        "content_hash": "",
    }).identified()
    fields = {"event_kind": ("string", "app_error"), "observer_name": ("string", "Edge.Example.COM.")}
    evidence = mapping_case(fields, ["application_error"], {"origin_v1": {"origin_fqdn": "edge.example.com"}})
    snapshot = make_snapshot(
        [normalized_rule("event_kind", "event_type")],
        mapping=make_mapping([normalized_rule("event_kind", "event_type")], evidence=[evidence]),
        event_types=event_types,
        origin=optional_origin,
    )

    execution = apply_factory(snapshot, make_record(fields))

    assert execution.ok, execution.errors
    assert execution.result.core.event_modules == ["origin_v1"]
    assert execution.result.applied_modules[0].values == {"origin_fqdn": "edge.example.com"}
    assert validate_factory_snapshot(snapshot) == []


def test_origin_v1_is_an_ordinary_declarative_module_with_generic_transforms_and_lineage():
    snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})

    execution = apply_factory(snapshot, record)

    assert execution.ok, execution.errors
    assert execution.result.core.event_type == ["backup"]
    assert execution.result.core.event_modules == ["origin_v1"]
    assert [module.name for module in execution.result.applied_modules] == ["origin_v1"]
    origin = execution.result.applied_modules[0]
    assert origin.content_hash == snapshot.modules[0].content_hash
    assert origin.description == snapshot.modules[0].description
    assert origin.fields == snapshot.modules[0].fields
    assert origin.values == {"origin_fqdn": "edge.example.com", "origin_ip": "192.0.2.10"}
    dumped = origin.model_dump(mode="json")
    assert dumped["description"] == "Model-authored event-source projection; no schema or runtime branch is owned by code"
    assert dumped["fields"][0] == {
        "name": "origin_fqdn",
        "type": "string",
        "description": "Normalized source FQDN",
        "aliases": ["source_fqdn"],
        "consumer": "Filter records by normalized source FQDN",
    }
    fqdn = next(item for item in execution.result.lineage if item.field == "origin_v1.origin_fqdn")
    assert fqdn.source_value == "Edge.Example.COM."
    assert fqdn.transforms == ["lowercase", "strip_trailing_dot"]
    assert fqdn.normalized_lineage is not None
    assert fqdn.normalized_lineage.rule == "observer_name_normalization_rule"
    assert "origin_fqdn" not in FactoryCore.model_fields
    assert "origin_ip" not in FactoryCore.model_fields


def test_legacy_module_metadata_is_optional_but_values_and_new_semantics_still_must_match():
    snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    record = make_record({"event_kind": ("string", "backup_job"), **origin_fields()})
    actual = apply_factory(snapshot, record).result
    legacy_origin = actual.applied_modules[0].model_copy(update={"description": None, "fields": None})
    legacy = actual.model_copy(update={"applied_modules": [legacy_origin]})

    dumped = legacy_origin.model_dump(mode="json")
    assert "description" not in dumped and "fields" not in dumped
    assert factory_result_matches(actual, legacy)
    assert not factory_result_matches(legacy, actual)
    forged_values = legacy.model_copy(update={
        "applied_modules": [legacy_origin.model_copy(update={"values": {"origin_ip": "192.0.2.99"}})],
    })
    assert not factory_result_matches(actual, forged_values)
    forged_semantics = actual.model_copy(update={
        "applied_modules": [actual.applied_modules[0].model_copy(update={"description": "Wrong purpose"})],
    })
    assert not factory_result_matches(actual, forged_semantics)


def snapshot_with_mapping_evidence(rules, record):
    execution = apply_factory(make_snapshot(rules), record)
    mapping = make_mapping(rules, evidence=[FactoryMappingEvidence(
        input=record,
        expected_core=execution.result.core,
        expected_modules={item.name: item.values for item in execution.result.applied_modules},
    )])
    return make_snapshot(mapping=mapping)


def test_factory_value_map_error_codes_are_catalogued():
    assert {
        "factory_value_map_domain_required",
        "factory_value_map_domain_mismatch",
        "factory_severity_map_nonmonotonic",
    } <= set(ERROR_CATALOG)


@pytest.mark.parametrize(("allowed_domains", "value_map", "expected_error"), [
    (None, {"4": "error"}, "factory_value_map_domain_required:event_severity:severity"),
    ({"severity": [4, 5]}, {"4": "error"}, "factory_value_map_domain_mismatch:event_severity:severity"),
    (
        {"severity": list(range(8))},
        {
            "0": "critical", "1": "critical", "2": "critical", "3": "error",
            "4": "warning", "5": "info", "6": "info", "7": "debug",
        },
        "factory_severity_map_nonmonotonic:event_severity:severity",
    ),
])
def test_factory_value_map_domain_and_numeric_severity_gates(allowed_domains, value_map, expected_error):
    rules = [
        normalized_rule("event_kind", "event_type"),
        normalized_rule("severity", "event_severity", value_map=value_map),
    ]
    record = make_record({
        "event_kind": ("string", "backup_job"),
        "severity": ("integer", 4 if allowed_domains is None or len(allowed_domains["severity"]) == 2 else 6),
        **origin_fields(),
    }, allowed_values=allowed_domains)

    errors = validate_factory_snapshot(snapshot_with_mapping_evidence(rules, record))

    assert expected_error in errors, errors


def test_complete_ordered_severity_domain_passes_validation():
    value_map = {
        "0": "debug", "1": "debug", "2": "info", "3": "info",
        "4": "warning", "5": "warning", "6": "error", "7": "critical",
    }
    rules = [
        normalized_rule("event_kind", "event_type"),
        normalized_rule("severity", "event_severity", value_map=value_map),
    ]
    record = make_record({
        "event_kind": ("string", "backup_job"),
        "severity": ("integer", 6),
        **origin_fields(),
    }, allowed_values={"severity": list(range(8))})

    assert validate_factory_snapshot(snapshot_with_mapping_evidence(rules, record)) == []


def test_runtime_rejects_uncovered_distinct_value_outside_stored_evidence():
    snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    assert validate_factory_snapshot(snapshot) == []
    record = make_record({
        "event_kind": ("string", "backup_job"),
        "unique_fact": ("string", "not-covered-by-any-rule"),
        **origin_fields(),
    })

    execution = apply_factory(snapshot, record)

    assert execution.ok is False
    assert "factory_unused_normalized_reasons_required:unique_fact" in execution.errors


def test_referenced_but_inapplicable_module_does_not_cover_normalized_value():
    skipped = backup_module().model_copy(update={
        "mappings": [normalized_rule("unique_fact", "job_name"), normalized_rule("backup_bytes", "bytes_written")],
        "content_hash": "",
    }).identified()
    snapshot = make_snapshot([normalized_rule("event_kind", "event_type")], modules=[skipped, process_module()])
    record = make_record({
        "event_kind": ("string", "backup_job"),
        "unique_fact": ("string", "not-covered-by-any-rule"),
        **origin_fields(),
    })

    execution = apply_factory(snapshot, record)

    assert execution.ok is False
    assert execution.errors == ["factory_unused_normalized_reasons_required:unique_fact"]


def test_direct_severity_mapping_requires_complete_closed_enum_domain():
    rules = [normalized_rule("event_kind", "event_type"), normalized_rule("severity_name", "event_severity")]
    record = make_record({
        "event_kind": ("string", "backup_job"),
        "severity_name": ("string", "warning"),
        **origin_fields(),
    }, allowed_values={"severity_name": ["warning", "notice"]})

    execution = apply_factory(make_snapshot(rules), record)

    assert execution.ok is False
    assert execution.errors == ["factory_value_map_domain_required:event_severity:severity_name"]

    evidence = FactoryMappingEvidence(
        input=record,
        expected_core=make_core(event_type=["backup"], event_severity="warning", event_modules=["origin_v1"]),
        expected_modules={"origin_v1": {"origin_fqdn": "edge.example.com", "origin_ip": "192.0.2.10"}},
    )
    stored = make_snapshot(mapping=make_mapping(rules, evidence=[evidence]))
    assert validate_factory_snapshot(stored) == []


def test_runtime_value_map_domain_and_numeric_severity_gates_apply_to_live_records():
    rules = [
        normalized_rule("event_kind", "event_type"),
        normalized_rule("severity", "event_severity", value_map={"4": "error"}),
    ]
    missing_domain = make_record({
        "event_kind": ("string", "backup_job"),
        "severity": ("integer", 4),
        **origin_fields(),
    })

    execution = apply_factory(make_snapshot(rules), missing_domain)

    assert execution.ok is False
    assert "factory_value_map_domain_required:event_severity:severity" in execution.errors

    reverse_rules = [
        normalized_rule("event_kind", "event_type"),
        normalized_rule("severity", "event_severity", value_map={
            "0": "critical", "1": "critical", "2": "critical", "3": "error",
            "4": "warning", "5": "info", "6": "info", "7": "debug",
        }),
    ]
    reverse = make_record({
        "event_kind": ("string", "backup_job"),
        "severity": ("integer", 6),
        **origin_fields(),
    }, allowed_values={"severity": list(range(8))})

    execution = apply_factory(make_snapshot(reverse_rules), reverse)

    assert execution.ok is False
    assert "factory_severity_map_nonmonotonic:event_severity:severity" in execution.errors


def test_dictionary_alias_severity_time_and_release_identities():
    rules = [
        normalized_rule("event_kind", "event_type"),
        normalized_rule("severity", "event_severity", value_map={"4": "error"}),
        normalized_rule("occurred_at", "event_timestamp"),
        normalized_rule("text", "message"),
    ]
    snapshot = make_snapshot(rules)
    fields = {
        "event_kind": ("string", "backup_job"),
        "severity": ("integer", 4),
        "occurred_at": ("timestamp", "2024-01-01T22:00:00-02:00"),
        "text": ("string", "Backup completed"),
        **origin_fields(),
        **backup_fields(),
    }

    execution = apply_factory(snapshot, make_record(fields, allowed_values={"severity": [4]}))

    assert execution.ok, execution.errors
    core = execution.result.core
    assert core.event_type == ["backup"]
    assert core.event_severity == "error"
    assert core.event_timestamp == datetime.fromisoformat("2024-01-02T00:00:00+00:00")
    assert core.message == "Backup completed"
    event_type_lineage = next(item for item in execution.result.lineage if item.field == "core.event_type")
    assert event_type_lineage.resolved_event_type_aliases == ["backup_job"]
    assert execution.result.releases.parser_release == 7
    assert execution.result.releases.normalization_release == 11
    assert execution.result.releases.factory_release == 3
    assert execution.result.releases.factory_content_hash == snapshot.content_hash
    assert execution.result.releases.event_type_dictionary_version == 4
    assert execution.result.releases.event_type_dictionary_content_hash == snapshot.event_types.content_hash


def test_event_type_dictionary_content_identity_is_order_independent_and_versioned():
    first = make_event_types().identified()
    reordered = FactoryEventTypeDictionary(
        version=99,
        values=list(reversed(first.values)),
    ).identified()

    assert first.content_hash == reordered.content_hash
    changed_refs = first.values[0].model_copy(update={"module_refs": ["origin_v1"]})
    changed = FactoryEventTypeDictionary(version=first.version, values=[changed_refs, *first.values[1:]]).identified()
    assert changed.content_hash != first.content_hash


def test_multiple_event_types_union_and_deduplicate_module_refs_through_one_generic_path():
    unreferenced = process_module("unreferenced_process")
    snapshot = make_snapshot(
        [normalized_rule("event_kinds", "event_type")],
        modules=[backup_module(), process_module(), unreferenced],
    )
    fields = {
        "event_kinds": ("json", ["scheduled", "backup_job", "backup", "scheduled"]),
        **origin_fields(),
        **backup_fields(),
        **process_fields(),
    }

    execution = apply_factory(snapshot, make_record(fields))

    assert execution.ok, execution.errors
    assert execution.result.core.event_type == ["backup", "scheduled_task"]
    refs = [
        ref
        for item in snapshot.event_types.values
        if item.value in execution.result.core.event_type
        for ref in item.module_refs
    ]
    assert refs.count("origin_v1") == 2
    assert refs.count("backup") == 2
    names = [module.name for module in execution.result.applied_modules]
    assert names == ["backup", "origin_v1", "process"]
    assert len(names) == len(set(names)) == len(set(refs))
    assert "unreferenced_process" not in names
    targets = [item.field for item in execution.result.lineage]
    assert len(targets) == len(set(targets))
    assert validate_factory_snapshot(snapshot) == []


def test_non_applicable_module_does_not_apply_but_cannot_hide_values():
    snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    fields = {
        "event_kind": ("string", "backup"),
        **origin_fields(),
        "record_kind": ("string", "network"),
    }

    execution = apply_factory(snapshot, make_record(fields))

    assert not execution.ok
    assert execution.errors == [
        "factory_unused_normalized_reasons_required:observer_ip",
        "factory_unused_normalized_reasons_required:observer_name",
        "factory_unused_normalized_reasons_required:record_kind",
    ]
    assert execution.result.core.event_type == ["backup"]
    assert execution.result.applied_modules == []
    assert not any(item.field.startswith("origin_v1.") for item in execution.result.lineage)


def test_unknown_event_type_activates_no_modules_and_replays_identical_errors():
    snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    record = make_record({
        "event_kind": ("string", "mystery"),
        **origin_fields(),
        **backup_fields(),
        **process_fields(),
    })

    first = apply_factory(snapshot, record)
    second = apply_factory(snapshot, record)

    assert first.ok is False
    assert_emitted_error(first.errors, "factory_event_type_unknown", "factory_event_type_unknown:event_type:mystery")
    assert first.errors == ["factory_event_type_unknown:event_type:mystery"]
    assert first.result.core.event_type == []
    assert first.result.applied_modules == []
    assert first.model_dump(mode="json") == second.model_dump(mode="json")


def test_applicable_module_is_all_or_nothing_when_one_input_is_absent():
    snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    record = make_record({
        "event_kind": ("string", "backup"),
        "backup_job": ("string", "nightly-sql"),
    })

    execution = apply_factory(snapshot, record)

    assert execution.ok is False
    assert_emitted_error(execution.errors, "factory_module_incomplete", "factory_module_incomplete:backup:bytes_written")
    assert execution.errors == ["factory_module_incomplete:backup:bytes_written"]
    assert execution.result.core.event_type == ["backup"]
    assert execution.result.applied_modules == []
    assert not any(item.field.startswith("backup.") for item in execution.result.lineage)


def test_module_mapping_preserves_upstream_lineage_and_replay_ignores_raw_evidence():
    snapshot = make_snapshot([normalized_rule("event_kinds", "event_type")])
    fields = {
        "event_kinds": ("json", ["backup", "scheduled_task"]),
        **origin_fields(),
        **backup_fields(),
        **process_fields(),
    }
    record = make_record(fields, raw="first RAW text")

    first = apply_factory(snapshot, record)
    changed_observation = record.observation.model_copy(update={"raw_evidence": "different RAW text"})
    second = apply_factory(snapshot, record.model_copy(update={"observation": changed_observation}))

    assert first.ok, first.errors
    assert first.model_dump(mode="json") == second.model_dump(mode="json")
    written = next(item for item in first.result.lineage if item.field == "backup.bytes_written")
    assert written.normalized_field == "backup_bytes"
    assert written.source_value == 120000
    assert written.value == 120000
    assert written.normalized_lineage is not None
    assert written.normalized_lineage.rule == "backup_bytes_normalization_rule"


def test_closed_severity_rejects_unproven_value_without_default():
    snapshot = make_snapshot([normalized_rule("severity", "event_severity")])
    execution = apply_factory(snapshot, make_record({"severity": ("string", "notice")}))

    assert execution.ok is False
    assert_emitted_error(
        execution.errors,
        "factory_invalid_field_type",
        "factory_invalid_field_type:event_severity:severity:notice",
    )
    assert execution.errors == ["factory_invalid_field_type:event_severity:severity:notice"]
    assert execution.result.core.event_severity is None
    assert execution.result.applied_modules == []


def test_positive_and_negative_module_evidence_mismatches_are_rejected():
    wrong_positive = origin_module().model_copy(update={
        "positive_evidence": [FactoryPositiveModuleEvidence(
            input=make_record(origin_fields()).observation,
            expected_values={"origin_fqdn": "wrong.example", "origin_ip": "192.0.2.10"},
        )],
    }).identified()
    positive_snapshot = make_snapshot(origin=wrong_positive)
    assert_emitted_error(
        validate_factory_snapshot(positive_snapshot),
        "factory_module_evidence_mismatch",
        "factory_module_evidence_mismatch:origin_v1:0",
    )

    wrong_negative = origin_module().model_copy(update={
        "negative_evidence": [FactoryNegativeModuleEvidence(
            input=make_record(origin_fields()).observation,
            reason="This incorrectly activates the module",
        )],
    }).identified()
    negative_snapshot = make_snapshot(origin=wrong_negative)
    assert_emitted_error(
        validate_factory_snapshot(negative_snapshot),
        "factory_module_negative_evidence_mismatch",
        "factory_module_negative_evidence_mismatch:origin_v1:0",
    )


def test_event_type_evidence_requires_origin_module():
    alternative = origin_module().model_copy(update={
        "name": "syslog_origin_v1",
        "aliases": [],
        "content_hash": "",
    }).identified()
    event_types = FactoryEventTypeDictionary(values=[FactoryEventType(
        value="origin_event",
        description="Event with origin facts projected outside the mandatory module",
        module_refs=["syslog_origin_v1"],
    )]).identified()
    event_type_rule = FactoryMappingRule.model_validate({
        "target": "event_type",
        "source_kind": "constant",
        "constant": "origin_event",
    })
    evidence = mapping_case(origin_fields(), ["origin_event"], {
        "syslog_origin_v1": {"origin_fqdn": "edge.example.com", "origin_ip": "192.0.2.10"},
    })
    snapshot = make_snapshot(
        mapping=make_mapping([event_type_rule], evidence=[evidence]),
        event_types=event_types,
        modules=[alternative],
    )

    execution = apply_factory(snapshot, make_record(origin_fields()))

    assert execution.ok, execution.errors
    assert execution.result.core.event_type == ["origin_event"]
    assert execution.result.core.event_modules == ["syslog_origin_v1"]
    assert validate_factory_snapshot(snapshot) == ["factory_required_module_missing:origin_v1"]


def test_core_evidence_requires_the_complete_exact_result():
    wrong = FactoryMappingEvidence(input=make_record({}), expected_core=make_core(message="invented"))
    snapshot = make_snapshot(mapping=make_mapping(evidence=[wrong]))

    assert_emitted_error(
        validate_factory_snapshot(snapshot),
        "factory_mapping_evidence_mismatch",
        "factory_mapping_evidence_mismatch:acme.events:0",
    )


def test_validation_exposes_bounded_expected_actual_evidence_diagnostics():
    wrong_origin = origin_module().model_copy(update={
        "positive_evidence": [FactoryPositiveModuleEvidence(
            input=make_record(origin_fields()).observation,
            expected_values={"origin_fqdn": "wrong.example", "origin_ip": "192.0.2.10"},
        )],
    }).identified()
    wrong = FactoryMappingEvidence(input=make_record({}), expected_core=make_core(message="invented"))
    snapshot = make_snapshot(mapping=make_mapping(evidence=[wrong]), origin=wrong_origin)

    report = FactoryWorkbench(snapshot, make_record({})).validate()

    assert report["ok"] is False
    diagnostics = {item["code"]: item for item in report["evidence_diagnostics"]}
    assert set(diagnostics) == {
        "factory_mapping_evidence_mismatch:acme.events:0",
        "factory_module_evidence_mismatch:origin_v1:0",
    }
    mapping = diagnostics["factory_mapping_evidence_mismatch:acme.events:0"]
    assert mapping["core_diff"] == [{"field": "message", "expected": "invented", "actual": None}]
    module = diagnostics["factory_module_evidence_mismatch:origin_v1:0"]
    assert module["expected_values"]["origin_fqdn"] == "wrong.example"
    assert module["actual_values"]["origin_fqdn"] == "edge.example.com"
    assert module["applicable"] is True


def test_registry_identity_and_required_origin_errors_are_catalogued_emitters():
    with pytest.raises(ValueError) as bad_hash:
        FactoryEventTypeDictionary(content_hash="stale")
    assert "factory_content_hash_mismatch" in str(bad_hash.value)

    with pytest.raises(ValueError) as bad_types:
        make_core(event_type=["scheduled_task", "backup"])
    assert "factory_event_type_set_invalid" in str(bad_types.value)

    with pytest.raises(ValueError) as missing_origin:
        FactorySnapshot(event_types=make_event_types(), modules=[backup_module()], mappings=[])
    assert "factory_required_module_missing:origin_v1" in str(missing_origin.value)
    assert "factory_required_module_missing" in str(missing_origin.value)


def test_mapping_selection_and_core_definition_errors_are_deterministic():
    no_mapping = make_snapshot(mapping=make_mapping()).model_copy(update={"mappings": [], "content_hash": ""}).identified()
    no_mapping_errors = apply_factory(no_mapping, make_record({})).errors
    assert_emitted_error(no_mapping_errors, "factory_mapping_not_found", "factory_mapping_not_found:acme.events:11")
    assert no_mapping_errors == ["factory_mapping_not_found:acme.events:11"]

    unknown_core = apply_factory(
        make_snapshot([normalized_rule("observer_name", "origin_fqdn")]),
        make_record({}),
    )
    assert_emitted_error(unknown_core.errors, "factory_unknown_core_field", "factory_unknown_core_field:origin_fqdn")

    duplicate = apply_factory(
        make_snapshot([normalized_rule("text", "message"), normalized_rule("other_text", "message")]),
        make_record({}),
    )
    assert_emitted_error(duplicate.errors, "factory_duplicate_mapping_target", "factory_duplicate_mapping_target:message")

    bad_source = apply_factory(make_snapshot([normalized_rule(None, "message")]), make_record({}))
    assert_emitted_error(bad_source.errors, "factory_invalid_mapping_source", "factory_invalid_mapping_source:message")

    unsupported_rule = normalized_rule("text", "message").model_copy(update={"transforms": ["uppercase"]})
    unsupported = apply_factory(make_snapshot([unsupported_rule]), make_record({}))
    assert_emitted_error(
        unsupported.errors,
        "factory_unsupported_transform",
        "factory_unsupported_transform:message:uppercase",
    )


def test_registry_relation_and_module_shape_errors_are_rejected_before_mapping():
    conflicting_types = FactoryEventTypeDictionary(values=[
        FactoryEventType(value="backup", description="Backup", aliases=["backup"], module_refs=["origin_v1"]),
    ])
    conflict = apply_factory(make_snapshot(event_types=conflicting_types), make_record({}))
    assert_emitted_error(conflict.errors, "factory_dictionary_conflict", "factory_dictionary_conflict:backup")

    missing_ref_types = FactoryEventTypeDictionary(values=[
        FactoryEventType(value="backup", description="Backup", module_refs=["missing_module"]),
    ])
    missing_ref = apply_factory(make_snapshot(event_types=missing_ref_types), make_record({}))
    assert_emitted_error(
        missing_ref.errors,
        "factory_module_reference_unknown",
        "factory_module_reference_unknown:backup:missing_module",
    )

    duplicate_mapping = make_mapping()
    conflict_mapping = make_snapshot(mapping=duplicate_mapping).model_copy(update={
        "mappings": [duplicate_mapping, duplicate_mapping],
        "content_hash": "",
    }).identified()
    mapping_conflict_errors = apply_factory(conflict_mapping, make_record({})).errors
    assert_emitted_error(mapping_conflict_errors, "factory_mapping_conflict", "factory_mapping_conflict:acme.events:11")

    bad_origin_fields = origin_module().fields[0].model_copy(update={"aliases": ["origin_fqdn"]})
    bad_origin = origin_module().model_copy(update={
        "fields": [bad_origin_fields, origin_module().fields[1]],
    }).identified()
    bad_module = apply_factory(make_snapshot(origin=bad_origin), make_record({}))
    assert_emitted_error(
        bad_module.errors,
        "factory_module_definition_invalid",
        "factory_module_definition_invalid:origin_v1:field_alias_conflict:origin_fqdn",
    )

    bad_condition = backup_module().model_copy(update={
        "applicability": FactoryApplicability(all_of=[FactoryCondition(field="backup_job")]),
    }).identified()
    invalid_condition = apply_factory(make_snapshot(modules=[bad_condition, process_module()]), make_record({}))
    assert_emitted_error(
        invalid_condition.errors,
        "factory_condition_invalid",
        "factory_condition_invalid:backup:all_of:0:backup_job",
    )


def test_dictionary_draft_adds_reuse_reviewed_type_with_alias_and_regression_evidence():
    active = make_snapshot()
    new_type = FactoryEventType(
        value="configuration_change",
        description="A distinct configuration mutation event",
        aliases=["config_change"],
    )
    candidate_types = FactoryEventTypeDictionary(values=[*active.event_types.values, new_type])
    new_case = mapping_case({"event_kind": ("string", "config_change")}, ["configuration_change"])
    candidate_mapping = make_mapping(
        [normalized_rule("event_kind", "event_type")],
        evidence=[mapping_case({}, []), new_case],
    )
    draft = make_draft(
        active,
        candidate_types,
        candidate_mapping,
        reuse_reviews=[FactoryReuseReview(
            value="configuration_change",
            considered=["backup", "scheduled_task", "application_error"],
            reason="Configuration mutation is distinct from jobs, schedules and application failures",
        )],
    )

    assert validate_factory_draft(draft, active) == []
    published = publish_factory_draft(draft, active)

    assert published.ok, published.errors
    assert published.release is not None
    assert published.release.version == active.version + 1
    assert published.release.event_types.version == active.event_types.version + 1
    assert published.release.content_hash != active.content_hash
    assert validate_factory_snapshot(published.release) == []
    replay = apply_factory(published.release, new_case.input)
    assert replay.ok, replay.errors
    assert replay.result.core.event_type == ["configuration_change"]
    assert replay.result.applied_modules == []


def test_dictionary_draft_extends_module_refs_only_with_exact_relation_evidence():
    initial_types = make_event_types()
    initial_backup = initial_types.values[0].model_copy(update={"module_refs": ["backup"]})
    initial_types = initial_types.model_copy(update={"values": [initial_backup, *initial_types.values[1:]]})
    old_backup_case = mapping_case(
        {"event_kind": ("string", "backup"), **backup_fields()},
        ["backup"],
        {"backup": {"job_name": "nightly-sql", "bytes_written": 120000}},
    )
    active_mapping = make_mapping(
        [normalized_rule("event_kind", "event_type")],
        evidence=[mapping_case({}, []), old_backup_case],
    )
    active = make_snapshot(mapping=active_mapping, event_types=initial_types)
    extended_backup = initial_types.values[0].model_copy(update={"module_refs": ["backup", "origin_v1"]})
    extended_types = initial_types.model_copy(update={"values": [extended_backup, *initial_types.values[1:]]})
    relation_case = mapping_case(
        {"event_kind": ("string", "backup"), **origin_fields(), **backup_fields()},
        ["backup"],
        {
            "backup": {"job_name": "nightly-sql", "bytes_written": 120000},
            "origin_v1": {"origin_fqdn": "edge.example.com", "origin_ip": "192.0.2.10"},
        },
    )
    candidate_mapping = active_mapping.model_copy(update={"evidence": [*active_mapping.evidence, relation_case]})
    draft = make_draft(active, extended_types, candidate_mapping)

    published = publish_factory_draft(draft, active)

    assert published.ok, published.errors
    assert published.release is not None
    backup_entry = next(item for item in published.release.event_types.values if item.value == "backup")
    assert backup_entry.module_refs == ["backup", "origin_v1"]
    assert validate_factory_snapshot(published.release) == []

    unproven_draft = make_draft(active, extended_types, active_mapping)
    unproven = publish_factory_draft(unproven_draft, active)
    assert unproven.ok is False
    assert unproven.release is None
    assert_emitted_error(
        unproven.errors,
        "factory_module_reference_evidence_required",
        "factory_module_reference_evidence_required:backup:origin_v1",
    )

    dangling_backup = initial_types.values[0].model_copy(update={"module_refs": ["backup", "missing_module"]})
    dangling_types = initial_types.model_copy(update={"values": [dangling_backup, *initial_types.values[1:]]})
    dangling = publish_factory_draft(make_draft(active, dangling_types, active_mapping), active)
    assert dangling.ok is False
    assert dangling.release is None
    assert_emitted_error(
        dangling.errors,
        "factory_module_reference_unknown",
        "factory_module_reference_unknown:backup:missing_module",
    )


def test_dictionary_evolution_rejects_duplicate_variants_and_unproven_additions():
    active = make_snapshot()
    rules = [normalized_rule("event_kind", "event_type")]
    duplicate_type = FactoryEventType(value="Backup", description="Duplicate spelling variant")
    duplicate_types = FactoryEventTypeDictionary(values=[*active.event_types.values, duplicate_type])
    duplicate_case = mapping_case({"event_kind": ("string", "Backup")}, ["Backup"])
    duplicate = publish_factory_draft(
        make_draft(
            active,
            duplicate_types,
            make_mapping(rules, evidence=[mapping_case({}, []), duplicate_case]),
            reuse_reviews=[FactoryReuseReview(
                value="Backup",
                considered=["backup"],
                reason="A review cannot make a spelling variant semantically distinct",
            )],
        ),
        active,
    )
    assert duplicate.ok is False
    assert duplicate.release is None
    assert_emitted_error(duplicate.errors, "factory_dictionary_conflict", "factory_dictionary_conflict:backup")

    vendor_type = FactoryEventType(value="acme_backup", description="Unjustified vendor spelling variant")
    vendor_types = FactoryEventTypeDictionary(values=[*active.event_types.values, vendor_type])
    vendor_case = mapping_case({"event_kind": ("string", "acme_backup")}, ["acme_backup"])
    no_reuse = publish_factory_draft(
        make_draft(active, vendor_types, make_mapping(rules, evidence=[mapping_case({}, []), vendor_case])),
        active,
    )
    assert no_reuse.ok is False
    assert_emitted_error(
        no_reuse.errors,
        "factory_dictionary_reuse_required",
        "factory_dictionary_reuse_required:acme_backup",
    )

    evidence_type = FactoryEventType(value="configuration_change", description="Distinct configuration mutation")
    evidence_types = FactoryEventTypeDictionary(values=[*active.event_types.values, evidence_type])
    no_type_evidence = publish_factory_draft(
        make_draft(
            active,
            evidence_types,
            make_mapping(),
            reuse_reviews=[FactoryReuseReview(
                value="configuration_change",
                considered=["application_error"],
                reason="Configuration mutation is not an application failure",
            )],
        ),
        active,
    )
    assert no_type_evidence.ok is False
    assert_emitted_error(
        no_type_evidence.errors,
        "factory_dictionary_evidence_required",
        "factory_dictionary_evidence_required:configuration_change",
    )

    old_error = active.event_types.values[2]
    aliased_error = old_error.model_copy(update={"aliases": [*old_error.aliases, "unproven_alias"]})
    aliased_types = FactoryEventTypeDictionary(values=[
        *active.event_types.values[:2],
        aliased_error,
    ])
    no_alias_evidence = publish_factory_draft(make_draft(active, aliased_types, make_mapping()), active)
    assert no_alias_evidence.ok is False
    assert_emitted_error(
        no_alias_evidence.errors,
        "factory_dictionary_alias_evidence_required",
        "factory_dictionary_alias_evidence_required:application_error:unproven_alias",
    )

    removed_types = FactoryEventTypeDictionary(values=active.event_types.values[:2])
    removal = publish_factory_draft(make_draft(active, removed_types, make_mapping()), active)
    assert removal.ok is False
    assert_emitted_error(removal.errors, "factory_dictionary_removal", "factory_dictionary_removal:application_error")


def test_module_draft_requires_reuse_evidence_for_new_schema():
    active = make_snapshot()
    additional = active.modules[0].model_copy(update={
        "name": "subject_v1",
        "aliases": [],
        "fields": [field.model_copy(update={"aliases": []}) for field in active.modules[0].fields],
        "content_hash": "",
    }).identified()
    candidate = active.model_copy(update={
        "version": 0,
        "event_types": active.event_types.model_copy(update={"version": 0}),
        "modules": [*active.modules, additional],
        "content_hash": "",
    }).identified()
    draft = FactoryRegistryDraft(
        base_factory_release=active.version,
        base_factory_content_hash=active.content_hash,
        candidate=candidate,
        reuse_reviews=[],
        module_reuse_reviews=[],
    )

    rejected = validate_factory_draft(draft, active)
    assert_emitted_error(rejected, "factory_module_reuse_required", "factory_module_reuse_required:subject_v1")
    reviewed = draft.model_copy(update={
        "module_reuse_reviews": [FactoryModuleReuseReview(
            name="subject_v1",
            considered=["origin_v1"],
            reason="Origin identifies the log emitter and cannot represent the independent account subject.",
        )],
    })
    assert validate_factory_draft(reviewed, active) == []


def test_dictionary_publication_rejects_stale_base_and_nonzero_draft_versions():
    active = make_snapshot()
    draft = FactoryRegistryDraft(
        base_factory_release=2,
        base_factory_content_hash=active.content_hash,
        candidate=active,
        reuse_reviews=[],
    )

    errors = validate_factory_draft(draft, active)

    assert_emitted_error(errors, "factory_stale_draft", f"factory_stale_draft:2:{active.content_hash}")
    assert "factory_draft_version_invalid" in errors
    rejected = publish_factory_draft(draft, active)
    assert rejected.ok is False
    assert rejected.release is None

    version_zero = active.model_copy(update={
        "version": 0,
        "event_types": active.event_types.model_copy(update={"version": 0}),
        "content_hash": "",
    }).identified()
    direct_draft = apply_factory(version_zero, make_record({}))
    assert direct_draft.ok is False
    assert direct_draft.errors == ["factory_draft_version_invalid"]
    assert direct_draft.result.releases.event_type_dictionary_version == 0
