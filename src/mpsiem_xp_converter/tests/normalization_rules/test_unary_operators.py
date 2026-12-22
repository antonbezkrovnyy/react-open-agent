"""Ordered unary operations share one representation and emission rule."""

import pytest

from mpsiem_xp_converter import ConversionStatus, NormRuleInput, NormRulesInput, convert_norm_rules
from mpsiem_xp_converter.lib.xp_converter import Lexer, Parser, translate_block_to_vrl, translate_to_vrl
from mpsiem_xp_converter.lib.xp_converter.ast import AstUnaryOp


FORMATS = ["TEXT", "JSON", "TABULAR", "EVENTLOG", "XML"]


def test_unary_enum_order_and_ownership_in_expression_tree():
    program = Parser().parse(Lexer().tokenize('JSON = \'\'\nreason = not -$a + --$b\n'))
    assert program is not None
    rule = program.rule
    expression = rule.body.chunks[0].expr
    assert expression.unary_operators == []
    assert expression.lhs_node.unary_operators == [AstUnaryOp.MINUS, AstUnaryOp.NOT]
    assert expression.rhs_node.unary_operators == [AstUnaryOp.MINUS, AstUnaryOp.MINUS]


@pytest.mark.parametrize("kind", FORMATS)
@pytest.mark.parametrize("expression,expected", [
    ('-$v', 'mp_string(mp_uminus(."$v"))'),
    ('not $v', 'mp_string(mp_not(."$v"))'),
    ('--$v', 'mp_string(mp_uminus(mp_uminus(."$v")))'),
    ('not not $v', 'mp_string(mp_not(mp_not(."$v")))'),
    ('not -$v', 'mp_string(mp_not(mp_uminus(."$v")))'),
    ('-not $v', 'mp_string(mp_uminus(mp_not(."$v")))'),
    ('-($a + $b)', 'mp_string(mp_uminus((mp_add(."$a", ."$b"))))'),
    ('not -($a + $b)', 'mp_string(mp_not(mp_uminus((mp_add(."$a", ."$b")))))'),
    ('-$a + not $b', 'mp_string(mp_add(mp_uminus(."$a"), mp_not(."$b")))'),
    ('lower(not -$v)', 'mp_lower(mp_not(mp_uminus(."$v")))'),
])
def test_unary_chains_in_all_formats(kind, expression, expected):
    rule = translate_to_vrl(f"{kind} = ''\nreason = {expression}\n", None, None)
    assert rule.rule_info is not None
    assert rule.rule_info.body == f'."reason" = {expected}\n'


@pytest.mark.parametrize("kind", FORMATS)
def test_unary_chain_in_condition_and_branch(kind):
    source = f'''{kind} = ''
COND = not not $v
if not -$v then
    reason = --$a
else
    reason = -not $b
endif
'''
    rule = translate_to_vrl(source, None, None).rule_info
    assert rule is not None and rule.body is not None
    assert rule.condition == 'mp_not(mp_not(."$v"))'
    assert 'if mp_bool(mp_not(mp_uminus(."$v")))' in rule.body
    assert '."reason" = mp_string(mp_uminus(mp_uminus(."$a")))' in rule.body
    assert '."reason" = mp_string(mp_uminus(mp_not(."$b")))' in rule.body


@pytest.mark.parametrize("kind", FORMATS)
def test_unary_chain_in_index(kind):
    rule = translate_to_vrl(f"{kind} = ''\nreason = $data[not not $i]\n", None, None)
    assert rule.rule_info is not None
    expected = 'mp_get(."$data", [mp_not(mp_not(."$i"))])'
    assert rule.rule_info.body == f'."reason" = mp_string({expected})\n'


@pytest.mark.parametrize("kind", FORMATS)
def test_unary_chain_uses_existing_local_variable_scope(kind):
    rule = translate_to_vrl(f"{kind} = ''\n$v = 1\nreason = not -$v\n", None, None)
    assert rule.rule_info is not None and rule.rule_info.body is not None
    value = '."$v"' if kind == "XML" else 'vrl_tmp_v'
    assert f'."reason" = mp_string(mp_not(mp_uminus({value})))' in rule.rule_info.body


@pytest.mark.parametrize("kind", FORMATS)
def test_unary_chain_in_subformula(kind):
    source = f'''JSON = ''
id = "parent"
subformula "child"
{kind} = ''
reason = -not $v
endsubformula
'''
    rule = translate_to_vrl(source, None, None)
    assert rule.subformulas is not None
    assert rule.subformulas["child"][0].body == '."reason" = mp_string(mp_uminus(mp_not(."$v")))\n'


def test_unary_chain_in_appendix():
    assert translate_block_to_vrl('reason = not -$v\ndatafield1 = not not $v\n') == (
        '."reason" = mp_string(mp_not(mp_uminus(."$v")));\n'
        '."datafield1" = mp_string(mp_not(mp_not(."$v")))\n'
    )


@pytest.mark.parametrize("kind", FORMATS)
@pytest.mark.parametrize("key,expected", [
    ('-1', 'mp_uminus(1)'), ('not true', 'mp_not(true)'),
    ('--1', 'mp_uminus(mp_uminus(1))'),
])
def test_unary_case_uses_expression_translation_instead_of_static_hash(kind, key, expected):
    source = f"{kind} = ''\nreason = switch $v case {key} \"match\" case 2 \"other\" endswitch\n"
    rule = translate_to_vrl(source, None, None).rule_info
    assert rule is not None and rule.body is not None
    body = rule.body
    assert 'switch_hash' not in body
    assert f'vrl_mp_tmp == {expected}' in body


@pytest.mark.parametrize("kind", FORMATS)
@pytest.mark.parametrize("body", ['reason = not', 'reason = -', 'reason = switch $v case not'])
def test_incomplete_unary_expression_keeps_failure_isolated(kind, body):
    output = convert_norm_rules(NormRulesInput(rules=[
        NormRuleInput(id="bad", name="bad", formula=f"{kind} = ''\n{body}\n"),
        NormRuleInput(id="good", name="good", formula='JSON = \'\'\nid = "good"\n'),
    ]))
    assert [row.status for row in output.results] == [ConversionStatus.FAILURE, ConversionStatus.SUCCESS]
    assert output.results[0].error_message is not None
    assert output.results[0].error_message.startswith('Возникла непредвиденная ошибка при конвертации правила: ')
    assert [rule.uuid for rule in output.rules] == ["good"]
