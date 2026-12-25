import pytest

from taxonomy_agent.engine.mp_siem import parse_mp_rule, render_mp_rule

from mp_siem_fixtures import rubackup_rule
from test_mp_siem_renderer import canonical_rubackup_text


pytestmark = [pytest.mark.mp, pytest.mark.reference_mp_siem_28_0]


def test_golden_parse_ast_and_text_round_trip_are_lossless():
    parsed = parse_mp_rule(canonical_rubackup_text())
    assert parsed.ok, parsed.errors
    assert parsed.errors == []
    assert parsed.rule == rubackup_rule()
    assert render_mp_rule(parsed.rule) == canonical_rubackup_text()
    reparsed = parse_mp_rule(render_mp_rule(rubackup_rule()))
    assert reparsed.ok, reparsed.errors
    assert reparsed.rule == rubackup_rule()


def test_supported_statement_whitespace_is_canonicalized_without_trimming_text_literals():
    source = canonical_rubackup_text()
    source = source.replace("TEXT = ", "TEXT   =   ", 1)
    source = source.replace('subject = "account"', 'subject   =   "account"', 1)
    parsed = parse_mp_rule(source)
    assert parsed.ok, parsed.errors
    assert parsed.rule == rubackup_rule()
    assert render_mp_rule(parsed.rule) == canonical_rubackup_text()


@pytest.mark.parametrize(("source", "code"), [
    ("", "mp_parse_error:missing_TEXT"),
    ("TEXT = 'x'", "mp_parse_error:missing_assignments"),
    ("TEXT = 'x", "mp_parse_error:unterminated_TEXT"),
    ("TEXT = '{datafield1=IPV4'\ndatafield1 = \"x\"", "mp_parse_error:unterminated_text_group"),
    ("TEXT = 'x}'\ndatafield1 = \"x\"", "mp_parse_error:unexpected_text_group_end"),
    ("TEXT = 'x'\nnot an assignment", "mp_parse_error:invalid_assignment"),
    ("TEXT = 'x'\ndatafield1 = \"x\"\ntrailing garbage", "mp_parse_error:invalid_assignment"),
    ('TEXT = "x"\ndatafield1 = "x"', "mp_unsupported_construct:TEXT_quote_style"),
])
def test_malformed_rule_and_quote_style_return_typed_parse_failures(source, code):
    parsed = parse_mp_rule(source)
    assert parsed.ok is False
    assert parsed.rule is None
    assert parsed.errors == [code]


@pytest.mark.parametrize("template", [
    "{datafield1=WORD}",
    "{REST}",
    "{datafield1=IPV4?}",
    "{datafield1=IPV4|}",
    "{}",
    "",
    "{$x=UNTIL}",
    "{$x=UNTIL()}",
    '{$x=UNTIL("|", "x")}',
    '{$x=KEYVALUE(" ", "=")}',
    '{$x=KEYVALUE}',
    '{{datafield1=IPV4}}',
    '{$x="static"}',
])
def test_unsupported_text_constructs_are_not_treated_as_opaque_literals(template):
    parsed = parse_mp_rule(f"TEXT = '{template}'\ndatafield1 = \"x\"")
    assert parsed.ok is False
    assert parsed.rule is None
    assert len(parsed.errors) == 1
    assert parsed.errors[0].startswith(("mp_unsupported_construct:", "mp_parse_error:"))


@pytest.mark.parametrize("expression", [
    "1",
    "true",
    "null",
    'lower($kv["user"])',
    '$kv[$key]',
    '$kv["user"][0]',
    'csv($kv["src"], "/", "")[1]',
    'csv($kv["src"], "/", "")',
    'csv($kv["src"], "/")[0]',
    'csv($version, "/", "")[0]',
    'other($kv["src"], "/", "")[0]',
])
def test_unsupported_assignment_expressions_return_stable_errors(expression):
    parsed = parse_mp_rule(f"TEXT = '{{$kv=KEYVALUE(\" \", \"=\", \"\")}}'\nsrc.ip = {expression}")
    assert parsed.ok is False
    assert parsed.rule is None
    assert len(parsed.errors) == 1
    assert parsed.errors[0].startswith(("mp_unsupported_construct:", "mp_parse_error:"))


def test_unsupported_cond_and_escaping_never_pass_as_valid_rules():
    cond = parse_mp_rule(canonical_rubackup_text() + "COND = (true)\n")
    assert cond.ok is False
    assert cond.errors == ["mp_unsupported_construct:expression"]
    escaped = parse_mp_rule('TEXT = \'{msgid="60\\\\3"}\'\nmsgid = "603"')
    assert escaped.ok is False
    assert escaped.errors == ["mp_unsupported_construct:string_escaping"]
