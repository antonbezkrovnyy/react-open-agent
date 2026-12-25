import pytest
from taxonomy_agent.domain.models.mapping import MappingDefinition, TaxonomyObservation
from taxonomy_agent.domain.models.taxonomy import TaxonomyField, TaxonomySnapshot, TaxonomyValue
from taxonomy_agent.engine.mapping import apply_mapping, validate_event


pytestmark = pytest.mark.reference_mp_siem_8_0


UUID = "123e4567-e89b-12d3-a456-426655440000"


def extended_taxonomy(taxonomy: TaxonomySnapshot, field_type: str) -> TaxonomySnapshot:
    values = taxonomy.values
    if field_type == "Enum":
        values = [*values, TaxonomyValue(field="custom.value", value="yes", description="test value")]
    return TaxonomySnapshot(
        version=2,
        taxonomy=taxonomy.taxonomy,
        fields=[*taxonomy.fields, TaxonomyField(
            name="custom.value",
            field_type=field_type,
            required=False,
            automatic=False,
            description="Custom nonautomatic type-validation field",
        )],
        values=values,
        categories=taxonomy.categories,
    )


@pytest.mark.parametrize(("field_type", "valid", "invalid", "error"), [
    ("Number", 12, True, "invalid_number:custom.value:True"),
    ("IPAddress", "192.0.2.1", "999.1.1.1", "invalid_ip:custom.value:999.1.1.1"),
    ("DateTime", "2023-02-12T10:00:30Z", "2023-02-12T13:00:30+03:00",
     "invalid_datetime_utc:custom.value:2023-02-12T13:00:30+03:00"),
    ("Enum", "yes", "no", "invalid_enum:custom.value:no"),
    ("String", "text", 1, "invalid_field_type:custom.value:String"),
    ("Bool", True, 1, "invalid_field_type:custom.value:Bool"),
    ("StringList", ["one", "two"], ["one", 2], "invalid_field_type:custom.value:StringList"),
    ("UUID", UUID, "not-a-uuid", "invalid_field_type:custom.value:UUID"),
    ("UUIDList", [UUID], [UUID, 1], "invalid_field_type:custom.value:UUIDList"),
    ("MACAddress", "00:53:00:B8:DF:B8", "not-a-mac", "invalid_field_type:custom.value:MACAddress"),
    ("Network", "192.0.2.0/24", "192.0.2.999/24", "invalid_field_type:custom.value:Network"),
    ("KeyValue", {"key": "value"}, ["not", "an", "object"], "invalid_field_type:custom.value:KeyValue"),
    ("List", ["Port ", 22], "not-a-list", "invalid_field_type:custom.value:List"),
    ("Buffer", [0, 255], [256], "invalid_field_type:custom.value:Buffer"),
    ("Null", None, 0, "invalid_field_type:custom.value:Null"),
])
def test_all_mp_types_are_validated(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
    field_type: str,
    valid: object,
    invalid: object,
    error: str,
):
    base = apply_mapping(definition, taxonomy, observation).event
    candidate_taxonomy = extended_taxonomy(taxonomy, field_type)
    assert validate_event({**base, "custom.value": valid}, candidate_taxonomy) == []
    errors = validate_event({**base, "custom.value": invalid}, candidate_taxonomy)
    assert error in errors


def test_required_empty_string_source_id_hostname_unknown_and_automatic_fields(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    event = apply_mapping(definition, taxonomy, observation).event
    assert "missing_required_field:status" in validate_event({**event, "status": ""}, taxonomy)
    assert "invalid_source_name:event_src.vendor:Cisco" in validate_event({**event, "event_src.vendor": "Cisco"}, taxonomy)
    assert "invalid_id_format:expected=namespace_vendor_title_transport_event-type" in validate_event(
        {**event, "id": "short_id"}, taxonomy
    )
    assert "invalid_event_src_hostname:192.0.2.1" in validate_event(
        {**event, "event_src.hostname": "192.0.2.1"}, taxonomy
    )
    assert "unknown_taxonomy_field:event_src" in validate_event({**event, "event_src": {"vendor": "cisco"}}, taxonomy)
    assert "automatic_field_forbidden:uuid" in validate_event({**event, "uuid": UUID}, taxonomy)


def test_deny_connection_status_describes_successful_denial(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    event = apply_mapping(definition, taxonomy, observation).event
    assert event["action"] == "deny"
    assert event["object"] == "connection"
    assert validate_event({**event, "status": "success"}, taxonomy) == []
    errors = validate_event({**event, "status": "failure"}, taxonomy)
    assert "semantic_action_result_conflict:deny:connection:failure" in errors


def test_explicit_null_constant_round_trips_with_lineage(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    from conftest import constant_rule

    candidate_taxonomy = extended_taxonomy(taxonomy, "Null")
    candidate = definition.model_copy(update={"mappings": [
        *definition.mappings,
        constant_rule("custom.value", None),
    ]})
    result = apply_mapping(candidate, candidate_taxonomy, observation)
    assert result.ok, result.errors
    assert "custom.value" in result.event
    assert result.event["custom.value"] is None
    provenance = next(item for item in result.lineage if item.field == "custom.value")
    assert provenance.source_kind == "constant"
    assert provenance.constant is None


def test_unsupported_taxonomy_type_is_explicit(
    definition: MappingDefinition,
    taxonomy: TaxonomySnapshot,
    observation: TaxonomyObservation,
):
    event = apply_mapping(definition, taxonomy, observation).event
    candidate = extended_taxonomy(taxonomy, "Float")
    assert "unsupported_taxonomy_type:custom.value:Float" in validate_event(
        {**event, "custom.value": 1.5}, candidate
    )
