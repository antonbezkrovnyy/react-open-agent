"""Native-derived slash grammar, equivalent Index AST and rule-local XML semantics."""
import json
import pickle
from pathlib import Path
import subprocess
import sys

import pytest

from mpsiem_xp_converter import ConversionStatus, NormRuleInput, NormRulesInput, convert_norm_rules
from mpsiem_xp_converter.lib.xp_converter import Lexer, Parser, translate_block_to_vrl, translate_to_vrl
from mpsiem_xp_converter.lib.xp_converter.ast import AstConst, AstTerm, AstVar
from mpsiem_xp_converter.lib.xp_converter.vrl_translator import to_vrl

MATRIX = json.loads((Path(__file__).parents[1] / 'fixtures/normalization_rules/xml_slash_syntax.json').read_text())
FORMATS = ['TEXT', 'JSON', 'TABULAR', 'EVENTLOG', 'XML']
AUDIT = json.loads((Path(__file__).parents[1] / 'fixtures/normalization_rules/xml_slash_audit.json').read_text())


def convert_with_neighbor(formula, name='candidate'):
    return convert_norm_rules(NormRulesInput(rules=[
        NormRuleInput(id='candidate', name=name, formula=formula),
        NormRuleInput(id='good', name='good', formula='JSON=""\nid="good"\n'),
    ]))


@pytest.mark.parametrize('row', MATRIX['cases'] + AUDIT['cases'], ids=lambda row: row['name'])
def test_saved_native_slash_syntax(row):
    result = convert_with_neighbor(row['formula'])
    success = row['compile_rc'] == 0
    assert result.results[0].status == (ConversionStatus.SUCCESS if success else ConversionStatus.FAILURE)
    assert result.results[1].status == ConversionStatus.SUCCESS
    assert [rule.uuid for rule in result.rules] == (['candidate', 'good'] if success else ['good'])
    if not success:
        error = result.results[0].error_message
        assert error is not None and error.startswith(('Возникла ошибка при конвертации правила: ',
                                                     'Возникла непредвиденная ошибка при конвертации правила: '))


@pytest.mark.parametrize('slash,bracket,path', [
    ('$root/child', '$root["child"]', ['child']),
    ('$root/item/01/@type', '$root["item"][1]["@type"]', ['item', 1, '@type']),
    ('$root/item[01][0]/leaf', '$root["item"][1][0]["leaf"]', ['item', 1, 0, 'leaf']),
    ('$root/item/1[0]', '$root["item"][1][0]', ['item', 1, 0]),
    ('$root/@a[0]', '$root["@a"][0]', ['@a', 0]),
    ('$root/@a/0', '$root["@a"][0]', ['@a', 0]),
    ('$root/0', '$root[0]', [0]),
    ('$root/a.b', '$root["a.b"]', ['a.b']),
    ('$root/anderson', '$root["anderson"]', ['anderson']),
    ('$root/true.child', '$root["true.child"]', ['true.child']),
    ('$root/child.', '$root["child."]', ['child.']),
    ('$root/@true', '$root["@true"]', ['@true']),
    ('$root / #comment\n item [ 1 ] / leaf', '$root["item"][1]["leaf"]', ['item', 1, 'leaf']),
])
def test_static_slash_selectors_and_xml_vrl_equal_bracket_access(slash, bracket, path):
    ast = Parser().parse(Lexer().tokenize('XML="root"\nreason=' + slash + '\n'))
    assert ast is not None and ast.rule is not None and ast.rule.body is not None
    node = ast.rule.body.chunks[0].expr.node
    assert isinstance(node, AstConst) and isinstance(node.value, AstVar) and node.value.id == '$root'
    assert node.list_illusion is True
    selectors = []
    for item in node.path:
        assert isinstance(item, AstTerm) and isinstance(item.node, AstConst)
        selectors.append(item.node.value)
    assert selectors == path
    for kind in ['XML', '!XML']:
        actual = translate_to_vrl(f'{kind}="root"\nreason={slash}\n', None, None)
        expected = translate_to_vrl(f'{kind}="root"\nreason={bracket}\n', None, None)
        assert actual == expected


@pytest.mark.parametrize('expression', [
    '$root/item["leaf"]', '$root/item[$i]', '$root/item[(1)]', '$root/item[1-1]',
    '$root/item[-1]', '$root/item[+1]', '$root/item[true]', '$root["item"]/leaf',
    '$root[0]/leaf', '$["root"]/leaf', 'json("{}")/leaf', '($root)/leaf',
    '"abc"/leaf', '[1]/0', '$root//leaf', '$root/leaf/', '$root/1abc',
])
@pytest.mark.parametrize('location', ['body', 'condition', 'child', 'appendix'])
def test_invalid_slash_is_not_a_following_array_statement(expression, location):
    source = f'reason={expression}\n'
    if location == 'condition':
        source = f'COND={expression}==null\nreason="bad"\n'
    if location != 'appendix':
        source = 'XML="root"\n' + source
    if location == 'child':
        source = 'JSON=""\nid="bad"\nsubformula "s"\n' + source + 'endsubformula\n'
    result = convert_with_neighbor(source, 'folder/appendix.xp' if location == 'appendix' else 'candidate')
    assert [row.status for row in result.results] == [ConversionStatus.FAILURE, ConversionStatus.SUCCESS]
    assert [rule.uuid for rule in result.rules] == ['good']
    assert result.appendix is None


@pytest.mark.parametrize('kind', FORMATS + ['appendix'])
@pytest.mark.parametrize('selector', ['/9223372036854775808', '/item[9223372036854775808]', '/' + '9' * 5000, '/item[' + '9' * 5000 + ']'])
def test_slash_i64_overflow_rejected_before_emitting_vrl(kind, selector):
    source = 'reason=$root' + selector + '\n'
    if kind != 'appendix':
        source = f'{kind}=""\n' + source
    result = convert_with_neighbor(source, 'appendix.xp' if kind == 'appendix' else 'candidate')
    assert result.results[0].status == ConversionStatus.FAILURE
    assert result.results[0].error_message == "Возникла ошибка при конвертации правила: Доступ через '/': целочисленный индекс вне диапазона i64"
    assert result.results[1].status == ConversionStatus.SUCCESS


@pytest.mark.parametrize('selector', ['/9223372036854775807', '/item[9223372036854775807]', '/' + '0' * 5000 + '1', '/item[' + '0' * 5000 + '1]'])
def test_slash_i64_limit_and_long_leading_zeros(selector):
    body = translate_block_to_vrl('reason=$root' + selector + '\n')
    assert body is not None and ('9223372036854775807' in body or body in (
        '."reason" = mp_string(mp_xml_get(."$root", [1]))\n', '."reason" = mp_string(mp_xml_get(."$root", ["item", 1]))\n'))


@pytest.mark.parametrize('segment', ['and', 'True', 'XML', 'COND', 'null', 'NULL', 'Null', 'nUlL', '1abc', '1.0', '@1'])
def test_invalid_whole_segment_has_russian_reason(segment):
    result = convert_with_neighbor('XML="root"\nreason=$root/' + segment + '\n')
    assert result.results[0].error_message == f"Возникла ошибка при конвертации правила: Недопустимый сегмент доступа через '/': '{segment}'"


def test_nested_slash_visits_conditions_functions_arrays_selectors_and_branches():
    source = '''XML="root"
COND=not $root/flag==null
reason=coalesce([$root/child],$saved[$root/key])
if $root/flag=="yes" then datafield1=$root/item[0] else datafield1=$root/@a endif
datafield2=switch $root/child case "7" $root/child endswitch
'''
    equivalent = source
    for slash, bracket in [('/flag', '["flag"]'), ('/child', '["child"]'), ('/key', '["key"]'),
                           ('/item[0]', '["item"][0]'), ('/@a', '["@a"]')]:
        equivalent = equivalent.replace(slash, bracket)
    actual = translate_to_vrl(source, None, None).rule_info
    assert actual == translate_to_vrl(equivalent, None, None).rule_info
    assert actual is not None and actual.body is not None
    assert 'mp_get(."$saved", [mp_xml_get(."$root", ["key","!"])])' in actual.body
    assert actual.condition == 'mp_eq(mp_not(mp_xml_get(."$root", ["flag","!"])), null)'


@pytest.mark.parametrize('parent,child', [('XML="root"', 'JSON=""'), ('JSON=""', 'XML="root"'),
                                          ('XML="root"', 'XML="other"')])
def test_slash_parent_child_scopes_are_independent(parent, child):
    source = f'''{parent}
reason=$root/child
subformula "s"
{child}
reason=$root/child
datafield1=$other/child
endsubformula
'''
    rule = translate_to_vrl(source, None, None)
    assert rule.rule_info is not None and rule.subformulas is not None
    assert ('["child","!"]' in (rule.rule_info.body or '')) == (parent == 'XML="root"')
    child_body = rule.subformulas['s'][0].body or ''
    root_path = '["child","!"]' if child == 'XML="root"' else '["child"]'
    other_path = '["child","!"]' if child == 'XML="other"' else '["child"]'
    assert f'mp_xml_get(."$root", {root_path})' in child_body
    assert f'mp_xml_get(."$other", {other_path})' in child_body


def test_slash_saved_overwritten_dotted_and_appendix_keep_existing_binding():
    source = '''XML="root"
$key="item"
$saved=$root[$key]
reason=$saved/0
$root="replacement"
datafield1=$root/child
datafield2=$root.name/child
'''
    rule = translate_to_vrl(source, None, None).rule_info
    assert rule is not None and rule.body is not None
    assert '."reason" = mp_string(mp_xml_get(."$saved", [0]))' in rule.body
    assert '."datafield1" = mp_string(mp_xml_get(."$root", ["child","!"]))' in rule.body
    assert '."datafield2" = mp_string(mp_xml_get(."$root.name", ["child"]))' in rule.body
    assert translate_block_to_vrl('reason=$root/item/1\n') == '."reason" = mp_string(mp_xml_get(."$root", ["item", 1]))\n'


@pytest.mark.parametrize('kind', FORMATS)
def test_ordinary_slash_implicit_first_differs_from_brackets_without_text_extraction(kind):
    rule = translate_to_vrl(f'''{kind}=""
$v=json('{{"rows":[{{"k":"first"}},{{"k":"second"}}]}}')
reason=$v/rows/k
datafield1=$v["rows"]["k"]
''', None, None).rule_info
    assert rule is not None and rule.body is not None
    base = '."$v"' if kind == 'XML' else 'vrl_tmp_v'
    assert f'."reason" = mp_string(mp_xml_get({base}, ["rows", "k"]))' in rule.body
    assert f'."datafield1" = mp_string(mp_get({base}, ["rows", "k"]))' in rule.body


def test_incomplete_slash_comment_terminates_without_regex_backtracking():
    source = 'XML="root"\nreason=$root/ ' + '#' * 200
    code = '''import sys
from mpsiem_xp_converter import NormRuleInput, NormRulesInput, convert_norm_rules, ConversionStatus
out=convert_norm_rules(NormRulesInput(rules=[NormRuleInput(id="bad",name="bad",formula=sys.stdin.read())]))
assert out.results[0].status==ConversionStatus.FAILURE
'''
    result = subprocess.run([sys.executable, '-c', code], input=source, capture_output=True, text=True, timeout=5)
    assert result.returncode == 0, result.stderr


def test_slash_can_be_used_in_repeated_emission_beside_ordinary_root():
    source = 'XML="root"\nreason=$root/child\ndatafield1=$["other"][0]\n'
    program = Parser().parse(Lexer().tokenize(source))
    assert program is not None and program.rule is not None
    # Ordinary emitter has no slash-specific state and does not mutate the AST.
    before = pickle.dumps(program.rule)
    assert to_vrl(program.rule, 0) == to_vrl(program.rule, 0)
    assert pickle.dumps(program.rule) == before


def test_slash_conflicts_choose_numeric_suffix_and_preserve_other_guards():
    table = Parser._lrtable
    assert len(table.sr_conflicts) == 47 and len(table.rr_conflicts) == 50
    bracket = [table.state_descriptions[s] for s, token, decision in table.sr_conflicts
               if token == '[' and decision == 'shift']
    assert len(bracket) == 6
    assert any('const -> slash_access . [' in state for state in bracket)
    assert any('const -> literal . [' in state for state in bracket)
    assert any('expr -> ( expr ) . [' in state for state in bracket)
    numeric = [table.state_descriptions[s] for s, token, decision in table.sr_conflicts
               if token == 'NUMBER' and decision == 'shift']
    assert sum('slash_access -> slash_access [ . NUMBER ]' in state for state in numeric) == 1
