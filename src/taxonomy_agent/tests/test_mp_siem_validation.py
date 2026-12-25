import pytest

from taxonomy_agent.domain.models.mp_siem import (
    MpSiemRule,
    MpSimpleToken,
    MpStaticCapture,
    MpTextChoice,
    MpUntilToken,
)
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot
from taxonomy_agent.engine.mp_siem import validate_mp_rule, validate_mp_variant
from taxonomy_agent.services.reference import load_taxonomy

from mp_siem_fixtures import (
    capture,
    field,
    lookup,
    minimal_mp28_taxonomy,
    rubackup_rule,
    rubackup_variant,
    string,
)


pytestmark = [pytest.mark.mp, pytest.mark.reference_mp_siem_28_0]


@pytest.fixture
def mp28() -> TaxonomySnapshot:
    return minimal_mp28_taxonomy()


def with_assignments(rule: MpSiemRule, assignments) -> MpSiemRule:
    return rule.model_copy(update={"assignments": tuple(assignments)})


def replace_expression(rule: MpSiemRule, target: str, expression) -> MpSiemRule:
    return with_assignments(rule, [
        item.model_copy(update={"expression": expression}) if item.target.name == target else item
        for item in rule.assignments
    ])


def test_valid_rubackup_variant_uses_minimal_28_reference_and_is_deterministic(mp28):
    variant = rubackup_variant(mp28)
    assert validate_mp_rule(variant.rule, mp28) == []
    assert validate_mp_variant(variant, mp28) == []
    first = validate_mp_variant(variant, mp28)
    second = validate_mp_variant(variant, mp28)
    assert first == second


def test_rubackup_variant_validates_against_full_bundled_28_reference():
    taxonomy = load_taxonomy("mp_siem_28.0")
    variant = rubackup_variant(taxonomy)
    assert taxonomy.taxonomy == "mp_siem_28.0"
    assert len(taxonomy.fields) == 301
    assert len(taxonomy.values) == 311
    assert len(taxonomy.categories) == 311
    assert taxonomy.content_hash == "46690162f81b263d3a8e3b09b63e2aa202af0a52498616eff3e9173ec4e05972"
    assert taxonomy.content_hash == variant.taxonomy_reference_hash
    assert validate_mp_variant(variant, taxonomy) == []


def test_28_variant_is_rejected_against_8_reference(mp28, taxonomy):
    errors = validate_mp_variant(rubackup_variant(mp28), taxonomy)
    assert "taxonomy_mismatch:expected=mp_siem_28.0:actual=mp_siem_8.0" in errors
    assert f"mp_reference_hash_mismatch:expected={mp28.content_hash}:actual={taxonomy.content_hash}" in errors


def test_reference_hash_mismatch_is_independent_of_syntax_version(mp28):
    variant = rubackup_variant(mp28).model_copy(update={"taxonomy_reference_hash": "0" * 64})
    assert variant.syntax_version == "28.0"
    assert validate_mp_variant(variant, mp28) == [
        f"mp_reference_hash_mismatch:expected={'0' * 64}:actual={mp28.content_hash}",
    ]


@pytest.mark.parametrize("required", [
    "time",
    "id",
    "event_src.vendor",
    "event_src.title",
    "event_src.category",
    "action",
    "object",
    "status",
    "importance",
])
def test_every_required_assignment_is_derived_from_28_snapshot(mp28, required):
    rule = with_assignments(rubackup_rule(), [
        item for item in rubackup_rule().assignments if item.target.name != required
    ])
    errors = validate_mp_rule(rule, mp28)
    assert f"missing_required_field:{required}" in errors


def test_direct_static_text_producer_satisfies_required_coverage(mp28):
    base = rubackup_rule()
    rule = with_assignments(base, [
        item for item in base.assignments if item.target.name != "event_src.vendor"
    ])
    parts = list(rule.text.parts)
    parts.insert(-1, MpStaticCapture(kind="static_capture", target=field("event_src.vendor"), value="astra"))
    rule = rule.model_copy(update={"text": rule.text.model_copy(update={"parts": tuple(parts)})})
    assert validate_mp_rule(rule, mp28) == []


def test_alternative_duplicate_is_allowed_but_text_body_and_assignment_duplicates_are_not(mp28):
    assert validate_mp_rule(rubackup_rule(), mp28) == []
    with_ip = with_assignments(rubackup_rule(), [
        *rubackup_rule().assignments,
        rubackup_rule().assignments[0].model_copy(update={
            "target": field("event_src.ip"),
            "expression": string("192.0.2.1"),
        }),
    ])
    assert "mp_duplicate_target:event_src.ip" in validate_mp_rule(with_ip, mp28)
    with_msgid = with_assignments(rubackup_rule(), [
        *rubackup_rule().assignments,
        rubackup_rule().assignments[0].model_copy(update={
            "target": field("msgid"),
            "expression": string("603"),
        }),
    ])
    assert "mp_duplicate_target:msgid" in validate_mp_rule(with_msgid, mp28)
    duplicated_subject = with_assignments(rubackup_rule(), [
        *rubackup_rule().assignments,
        rubackup_rule().assignments[0],
    ])
    assert "mp_duplicate_target:subject" in validate_mp_rule(duplicated_subject, mp28)


def test_unknown_and_automatic_targets_are_rejected_in_text_and_assignments(mp28):
    base = rubackup_rule()
    unknown = with_assignments(base, [
        *base.assignments,
        base.assignments[0].model_copy(update={"target": field("not.a.field"), "expression": string("x")}),
    ])
    assert "unknown_taxonomy_field:not.a.field" in validate_mp_rule(unknown, mp28)
    automatic = with_assignments(base, [
        *base.assignments,
        base.assignments[0].model_copy(update={"target": field("event_src.host"), "expression": string("host")}),
    ])
    assert "automatic_field_forbidden:event_src.host" in validate_mp_rule(automatic, mp28)
    choice = base.text.parts[0]
    assert isinstance(choice, MpTextChoice)
    options = list(choice.options)
    options[0] = capture(MpSimpleToken(kind="IPV4"), "event_src.host")
    direct = base.model_copy(update={"text": base.text.model_copy(update={"parts": (
        choice.model_copy(update={"options": tuple(options)}),
        *base.text.parts[1:],
    )})})
    errors = validate_mp_rule(direct, mp28)
    assert "automatic_field_forbidden:event_src.host" in errors


@pytest.mark.parametrize(("token", "target", "expected", "actual"), [
    (MpSimpleToken(kind="IPV4"), "datafield1", "String", "IPAddress"),
    (MpSimpleToken(kind="IPV6"), "datafield1", "String", "IPAddress"),
    (MpSimpleToken(kind="HOSTNAME"), "src.ip", "IPAddress", "String"),
    (MpSimpleToken(kind="NUMBER"), "datafield1", "String", "Number"),
])
def test_simple_capture_type_mismatches(mp28, token, target, expected, actual):
    base = rubackup_rule()
    choice = base.text.parts[0]
    assert isinstance(choice, MpTextChoice)
    options = list(choice.options)
    options[0] = capture(token, target)
    rule = base.model_copy(update={"text": base.text.model_copy(update={"parts": (
        choice.model_copy(update={"options": tuple(options)}),
        *base.text.parts[1:],
    )})})
    assert f"mp_capture_type_mismatch:{target}:expected={expected}:actual={actual}" in validate_mp_rule(rule, mp28)


def test_until_number_and_keyvalue_capture_type_checks(mp28):
    base = rubackup_rule()
    parts = list(base.text.parts)
    parts[5] = capture(MpUntilToken(kind="UNTIL", delimiter="|"), "numfield1")
    until_rule = base.model_copy(update={"text": base.text.model_copy(update={"parts": tuple(parts)})})
    assert "mp_capture_type_mismatch:numfield1:expected=Number:actual=String" in validate_mp_rule(until_rule, mp28)
    parts = list(base.text.parts)
    parts[-1] = capture(parts[-1].token, "datafield1")
    kv_rule = base.model_copy(update={"text": base.text.model_copy(update={"parts": tuple(parts)})})
    assert "mp_capture_type_mismatch:datafield1:expected=String:actual=KeyValue" in validate_mp_rule(kv_rule, mp28)


def test_undefined_wrong_type_and_duplicate_variables_are_typed_errors(mp28):
    undefined = replace_expression(rubackup_rule(), "subject.account.name", lookup("user", "missing"))
    assert "mp_undefined_variable:missing" in validate_mp_rule(undefined, mp28)
    wrong = replace_expression(rubackup_rule(), "subject.account.name", lookup("user", "version"))
    assert (
        "mp_expression_type_mismatch:subject.account.name:expected=KeyValue:variable=String"
        in validate_mp_rule(wrong, mp28)
    )
    base = rubackup_rule()
    parts = list(base.text.parts)
    parts[2] = capture(MpSimpleToken(kind="NUMBER"), "$version")
    duplicate = base.model_copy(update={"text": base.text.model_copy(update={"parts": tuple(parts)})})
    assert "mp_duplicate_variable:version" in validate_mp_rule(duplicate, mp28)


def test_keyvalue_must_be_terminal(mp28):
    base = rubackup_rule()
    parts = list(base.text.parts)
    keyvalue = parts.pop()
    parts.insert(0, keyvalue)
    rule = base.model_copy(update={"text": base.text.model_copy(update={"parts": tuple(parts)})})
    assert "mp_keyvalue_not_terminal:kv" in validate_mp_rule(rule, mp28)


@pytest.mark.parametrize(("target", "expression", "suffix"), [
    ("action", lookup("event_action"), "expected=Enum:expression=key_lookup"),
    ("time", rubackup_rule().assignments[6].expression, "expected=DateTime:expression=csv_index"),
    ("object.type", rubackup_rule().assignments[6].expression, "expected=String:expression=csv_index"),
])
def test_dynamic_expression_target_mismatches(mp28, target, expression, suffix):
    rule = replace_expression(rubackup_rule(), target, expression)
    assert f"mp_expression_type_mismatch:{target}:{suffix}" in validate_mp_rule(rule, mp28)


@pytest.mark.parametrize(("target", "value", "error"), [
    ("action", "block", "invalid_enum:action:block"),
    ("event_src.category", "Other", "invalid_enum:event_src.category:Other"),
    ("importance", "low", "invalid_enum:importance:low"),
    ("event_src.vendor", "Astra", "invalid_source_name:event_src.vendor:Astra"),
    ("event_src.title", "ru backup", "invalid_source_name:event_src.title:ru backup"),
    ("id", "short_id", "invalid_id_format:expected=namespace_vendor_title_transport_event-type"),
    ("src.ip", "not-an-ip", "invalid_ip:src.ip:not-an-ip"),
    ("time", "2026-01-01T12:00:00+03:00", "invalid_datetime_utc:time:2026-01-01T12:00:00+03:00"),
])
def test_concrete_assignment_values_reuse_existing_event_validation(mp28, target, value, error):
    rule = replace_expression(rubackup_rule(), target, string(value))
    assert error in validate_mp_rule(rule, mp28)


def test_empty_required_constant_does_not_count_as_a_value(mp28):
    rule = replace_expression(rubackup_rule(), "action", string(""))
    errors = validate_mp_rule(rule, mp28)
    assert "missing_required_field:action" in errors
    assert "invalid_enum:action:" in errors


def test_validation_errors_have_stable_order_on_repeated_input(mp28):
    base = rubackup_rule()
    invalid = with_assignments(base, [
        item for item in base.assignments if item.target.name not in {"time", "status"}
    ])
    first = validate_mp_rule(invalid, mp28)
    second = validate_mp_rule(invalid, mp28)
    assert first == second
    assert first == ["missing_required_field:status", "missing_required_field:time"]
