"""Root names require a string token; later Index segments accept expressions."""

import pytest

from mpsiem_xp_converter import ConversionStatus, NormRuleInput, NormRulesInput, convert_norm_rules
from mpsiem_xp_converter.lib.xp_converter import Lexer, translate_to_vrl


FORMATS = ["TEXT", "JSON", "TABULAR", "EVENTLOG", "XML"]
INVALID_ROOTS = [
    '$[+"root"]', '$[("root")]', '$[$key]', '$[0]', '$[null]',
    '$[true]', '$["ro" + "ot"]', '$[]', '$', '$["root"',
]
PARSE_FAILURE = "Возникла непредвиденная ошибка при конвертации правила: "


def test_standalone_dollar_is_distinct_from_variable_names():
    assert [(token.type, token.value) for token in Lexer().tokenize('$root $root.child $["root"]')] == [
        ("ID", "$root"), ("ID", "$root.child"), ("ROOT", "$"),
        ("[", "["), ("STRING", "root"), ("]", "]"),
    ]


@pytest.mark.parametrize("kind", FORMATS)
@pytest.mark.parametrize("expression,ordinary_path,xml_path", [
    ('$["root"]', None, '["!"]'),
    ('$["root"]["child"]', '["child"]', '["child","!"]'),
    ('$["root"][+0]', '[0]', '[]'),
    ('$["root"][(0)]', '[(0)]', '[]'),
    ('$root[+"child"]', '["child"]', '["child","!"]'),
    ('$root[("child")]', '[("child")]', '[("child"),"!"]'),
    ('$root[$key]', '[."$key"]', '[."$key"]'),
    ('$["root"][$key]', '[."$key"]', '[."$key"]'),
])
def test_valid_root_and_index_expressions_preserve_vrl(kind, expression, ordinary_path, xml_path):
    rule = translate_to_vrl(f"{kind} = 'root'\nreason = {expression}\n", None, None)
    assert rule.rule_info is not None
    expected = (f'mp_xml_get(."$root", {xml_path})' if kind == "XML"
                else f'mp_get(."$root", {ordinary_path})' if ordinary_path else '."$root"')
    assert rule.rule_info.body == f'."reason" = mp_string({expected})\n'


@pytest.mark.parametrize("kind", FORMATS)
def test_root_access_in_condition(kind):
    rule = translate_to_vrl(
        f"{kind} = 'root'\nCOND = $[\"root\"][\"child\"] == \"x\"\nreason = \"ok\"\n",
        None, None,
    )
    assert rule.rule_info is not None
    access = ('mp_xml_get(."$root", ["child","!"])' if kind == "XML"
              else 'mp_get(."$root", ["child"])')
    assert rule.rule_info.condition == f'mp_eq({access}, "x")'


@pytest.mark.parametrize("kind", FORMATS)
@pytest.mark.parametrize("expression", INVALID_ROOTS)
@pytest.mark.parametrize("location", ["body", "condition", "subformula"])
def test_invalid_root_is_a_parse_failure_and_keeps_next_rule(kind, expression, location):
    if location == "condition":
        formula = f"{kind} = 'root'\nCOND = {expression} == null\nreason = \"bad\"\n"
    else:
        formula = f"{kind} = 'root'\nreason = {expression}\n"
    if location == "subformula":
        formula = f'JSON = \'\'\nid = "bad"\nsubformula "child"\n{formula}endsubformula\n'
    output = convert_norm_rules(NormRulesInput(rules=[
        NormRuleInput(id="bad", name="bad", formula=formula),
        NormRuleInput(id="good", name="good", formula='JSON = \'\'\nid = "good"\n'),
    ]))
    assert [row.status for row in output.results] == [ConversionStatus.FAILURE, ConversionStatus.SUCCESS]
    assert output.results[0].error_message is not None
    assert output.results[0].error_message.startswith(PARSE_FAILURE)
    assert [rule.uuid for rule in output.rules] == ["good"]


def test_root_access_in_appendix_preserves_vrl():
    output = convert_norm_rules(NormRulesInput(rules=[NormRuleInput(
        id="appendix", name="Folder/appendix.xp", formula='reason = $["root"][+0]\n',
    )]))
    assert output.results[0].status == ConversionStatus.SUCCESS
    assert output.appendix == '."reason" = mp_string(mp_get(."$root", [0]))\n'


@pytest.mark.parametrize("expression", INVALID_ROOTS)
def test_invalid_root_in_appendix_is_a_parse_failure(expression):
    output = convert_norm_rules(NormRulesInput(rules=[NormRuleInput(
        id="appendix", name="Folder/appendix.xp", formula=f"reason = {expression}\n",
    )]))
    assert output.results[0].status == ConversionStatus.FAILURE
    assert output.results[0].error_message is not None
    assert output.results[0].error_message.startswith(PARSE_FAILURE)
    assert output.appendix is None
