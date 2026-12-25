import pytest
from pydantic import ValidationError

from taxonomy_agent.domain.models.mp_siem import (
    MpCsvIndex,
    MpKeyValueToken,
    MpSimpleToken,
    MpStaticCapture,
    MpStringLiteral,
    MpTextCapture,
    MpTextChoice,
    MpTextLiteral,
)

from mp_siem_fixtures import lookup, minimal_mp28_taxonomy, rubackup_rule, rubackup_variant, string


pytestmark = [pytest.mark.mp, pytest.mark.reference_mp_siem_28_0]


def test_rubackup_ast_has_closed_tokens_static_capture_and_thirteen_assignments():
    rule = rubackup_rule()
    assert len(rule.text.parts) == 10
    choice = rule.text.parts[0]
    assert isinstance(choice, MpTextChoice)
    assert [option.token.kind for option in choice.options] == ["IPV4", "IPV6", "HOSTNAME"]
    assert [option.target.name for option in choice.options if option.target is not None] == [
        "event_src.ip",
        "event_src.ip",
        "event_src.hostname",
    ]
    anonymous = [part for part in rule.text.parts if isinstance(part, MpTextCapture) and part.target is None]
    assert len(anonymous) == 2
    assert all(isinstance(part.token, MpSimpleToken) and part.token.kind == "NUMBER" for part in anonymous)
    static = next(part for part in rule.text.parts if isinstance(part, MpStaticCapture))
    assert static.target.name == "msgid"
    assert static.value == "603" and type(static.value) is str
    keyvalue = rule.text.parts[-1]
    assert isinstance(keyvalue, MpTextCapture)
    assert isinstance(keyvalue.token, MpKeyValueToken)
    assert keyvalue.token.pair_separator == " "
    assert keyvalue.token.key_separator == "="
    assert keyvalue.token.value_escape == ""
    assert len(rule.assignments) == 13
    source_ip = next(item for item in rule.assignments if item.target.name == "src.ip")
    assert isinstance(source_ip.expression, MpCsvIndex)
    assert source_ip.expression.source.key.value == "src"
    assert source_ip.expression.delimiter.value == "/"
    assert source_ip.expression.escape.value == ""
    assert source_ip.expression.index == 0


def test_variant_preserves_28_syntax_target_and_exact_reference_identity():
    taxonomy = minimal_mp28_taxonomy()
    variant = rubackup_variant(taxonomy)
    assert variant.target == "mp_siem_28.0"
    assert variant.syntax_version == "28.0"
    assert variant.taxonomy_reference_hash == taxonomy.content_hash
    assert variant.semantic_spec_hash == "a" * 64
    assert taxonomy.taxonomy == "mp_siem_28.0"
    assert len([item for item in taxonomy.fields if item.required]) == 9


@pytest.mark.parametrize("payload", [
    {"kind": "literal", "text": ""},
    {"kind": "literal", "text": "bad{literal"},
    {"kind": "literal", "text": "bad\nliteral"},
    {"kind": "string", "value": 'bad"escape'},
    {"kind": "string", "value": "bad\\escape"},
    {"kind": "string", "value": "bad'escape"},
])
def test_text_and_string_models_reject_empty_or_unverified_escaping(payload):
    model = MpStringLiteral if payload["kind"] == "string" else MpTextLiteral
    with pytest.raises(ValidationError):
        model.model_validate(payload)


def test_choice_index_extra_fields_and_separator_width_are_closed():
    with pytest.raises(ValidationError):
        MpTextChoice(
            kind="choice",
            options=(MpTextCapture(kind="capture", target=None, token=MpSimpleToken(kind="NUMBER")),),
        )
    with pytest.raises(ValidationError):
        MpCsvIndex(
            kind="csv_index",
            source=lookup("src"),
            delimiter=string("/"),
            escape=string(""),
            index=1,
        )
    with pytest.raises(ValidationError):
        MpStringLiteral.model_validate({"kind": "string", "value": "x", "unexpected": True})
    with pytest.raises(ValidationError):
        MpKeyValueToken(kind="KEYVALUE", pair_separator="  ", key_separator="=", value_escape="")
    with pytest.raises(ValidationError):
        MpKeyValueToken(kind="KEYVALUE", pair_separator=" ", key_separator="=", value_escape="\\\\")
