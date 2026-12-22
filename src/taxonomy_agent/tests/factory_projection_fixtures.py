"""Shared model-authored Factory projection fixtures used by unit and integration tests."""

from datetime import datetime, timezone
import os
from pathlib import Path

from normalization_agent.domain.models.registry import NormalizationResult

from taxonomy_agent.domain.models.factory import (
    FACTORY_ARCHIVE_SCHEMA_VERSION,
    FactoryApplicability,
    FactoryArchiveEnvelope,
    FactoryCondition,
    FactoryMappingRule,
    FactoryModuleDefinition,
    FactoryModuleField,
    FactoryNegativeModuleEvidence,
    FactoryPositiveModuleEvidence,
)
from taxonomy_agent.engine.factory import apply_factory
from taxonomy_agent.services.factory_materialization import ProjectionPlan

from test_factory import (
    RECORD_ID,
    backup_fields,
    backup_module,
    make_event_types,
    make_record,
    make_snapshot,
    normalized_rule,
    origin_fields,
    process_module,
)


def prefixed_path(path: Path) -> Path:
    """Match the Windows long-path prefix used by FactoryProjectionStore for tests."""
    resolved = path.resolve()
    if os.name == "nt" and not str(resolved).startswith("\\\\?\\"):
        return Path("\\\\?\\" + str(resolved))
    return resolved


def normalization_for(record) -> NormalizationResult:
    return NormalizationResult(
        ok=True,
        parser_id=record.observation.parser.parser_id,
        raw=record.observation.raw_evidence,
        context=record.observation.context,
        captures={},
        normalized={item.name: item.value for item in record.observation.normalized},
        lineage=[item.lineage for item in record.observation.normalized],
        unused_captures={},
        errors=[],
        parser_trace=[],
    )


def origin_envelope(
    *,
    tenant_id="tenant-a",
    record_id=RECORD_ID,
    received_timestamp="2026-01-02T03:04:05+03:00",
    include_backup=False,
):
    fields = {"event_kind": ("string", "backup_job"), **origin_fields()}
    if include_backup:
        fields.update(backup_fields())
    record = make_record(fields).model_copy(update={
        "record_id": record_id,
        "tenant_id": tenant_id,
        "received_timestamp": datetime.fromisoformat(received_timestamp),
        "raw_reference": f"opaque://{record_id}",
    })
    snapshot = make_snapshot([normalized_rule("event_kind", "event_type")])
    execution = apply_factory(snapshot, record)
    assert execution.ok, execution.errors
    return FactoryArchiveEnvelope(
        schema_version=FACTORY_ARCHIVE_SCHEMA_VERSION,
        input=record,
        normalization=normalization_for(record),
        expected=execution.result,
    ).identified(), snapshot


def all_types_module():
    fields = {
        "text": "string",
        "signed": "integer",
        "ratio": "number",
        "flag": "boolean",
        "address": "ip",
        "occurred": "timestamp",
        "payload": "json",
    }
    values = {
        "text": "example",
        "signed": -42,
        "ratio": 1.25,
        "flag": True,
        "address": "2001:db8::1",
        "occurred": "2026-01-01T01:02:03+03:00",
        "payload": {"nested": [1, False, None]},
    }
    typed = {name: (field_type, values[name]) for name, field_type in fields.items()}
    positive = make_record({**typed, "event_source": ("string", "192.0.2.1")}).observation
    negative = make_record(typed).observation
    mappings = [
        FactoryMappingRule(target=name, source_kind="normalized_field", source=name)
        for name in sorted(fields)
    ]
    expected = {
        "text": "example",
        "signed": -42,
        "ratio": 1.25,
        "flag": True,
        "address": "2001:db8::1",
        "occurred": "2025-12-31T22:02:03Z",
        "payload": '{"nested":[1,false,null]}',
    }
    module = FactoryModuleDefinition(
        name="all_types",
        description="Generic projection fixture covering every supported FieldType",
        fields=[
            FactoryModuleField(
                name=name,
                type=field_type,
                description=f"Declared {field_type} projection value",
                consumer=f"Read {name} through the typed module search API",
            )
            for name, field_type in sorted(fields.items())
        ],
        applicability=FactoryApplicability(all_of=[FactoryCondition(field="event_source", present=True)]),
        mappings=mappings,
        positive_evidence=[FactoryPositiveModuleEvidence(input=positive, expected_values=expected)],
        negative_evidence=[FactoryNegativeModuleEvidence(
            input=negative,
            reason="The all-types module requires event_source evidence",
        )],
    ).identified()
    return module, typed, expected


def all_types_envelope(*, tenant_id="tenant-a", record_id=RECORD_ID):
    module, typed, _ = all_types_module()
    record = make_record({
        **typed,
        "event_source": ("string", "192.0.2.1"),
        "event_kind": ("string", "backup_job"),
        "event_time": ("timestamp", "2026-01-01T01:02:03+03:00"),
    }).model_copy(update={
        "record_id": record_id,
        "tenant_id": tenant_id,
        "received_timestamp": datetime(2026, 1, 2, tzinfo=timezone.utc),
        "raw_reference": f"opaque://{record_id}",
    })
    types = make_event_types()
    backup = types.values[0].model_copy(update={"module_refs": ["all_types"]})
    snapshot = make_snapshot(
        [normalized_rule("event_kind", "event_type"), normalized_rule("event_time", "event_timestamp")],
        event_types=types.model_copy(update={"values": [backup, *types.values[1:]]}),
        modules=[module, backup_module(), process_module()],
        origin=None,
    ).model_copy(update={"content_hash": ""}).identified()
    execution = apply_factory(snapshot, record)
    assert execution.ok, execution.errors
    return FactoryArchiveEnvelope(
        schema_version=FACTORY_ARCHIVE_SCHEMA_VERSION,
        input=record,
        normalization=normalization_for(record),
        expected=execution.result,
    ).identified(), snapshot, module


def plan_for_test(service, envelope, snapshot, module_name: str) -> ProjectionPlan:
    core = envelope.expected.core
    return service.plan(
        tenant_id=str(core.tenant_id),
        module_name=module_name,
        factory_release=snapshot.version,
        received_start=core.received_timestamp.replace(hour=0, minute=0, second=0, microsecond=0),
        received_before=core.received_timestamp.replace(hour=23, minute=59, second=59, microsecond=999999),
    )
