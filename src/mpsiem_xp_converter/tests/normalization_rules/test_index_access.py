"""Common XP Index syntax and emission, pinned to the saved KBT 28.0.659 matrix."""
import json
import pickle
from collections import Counter
from pathlib import Path

import pytest

from mpsiem_xp_converter import ConversionStatus, NormRuleInput, NormRulesInput, convert_norm_rules
from mpsiem_xp_converter.lib.xp_converter import Lexer, Parser, RuleInfo, translate_block_to_vrl, translate_to_vrl
from mpsiem_xp_converter.lib.xp_converter.ast import AstVar
from mpsiem_xp_converter.lib.xp_converter.vrl_translator import to_vrl
from mpsiem_xp_converter.lib.xp_converter.xml_lowering import lower_xml_rule

FORMATS = ['TEXT', 'JSON', 'TABULAR', 'EVENTLOG', 'XML']
FAILURE = 'Возникла непредвиденная ошибка при конвертации правила: '
MATRIX = json.loads((Path(__file__).parents[1] / 'fixtures/normalization_rules/index_syntax.json').read_text())['cases']


def convert_with_neighbor(formula, name='bad'):
    return convert_norm_rules(NormRulesInput(rules=[
        NormRuleInput(id='candidate', name=name, formula=formula),
        NormRuleInput(id='good', name='good', formula='JSON=""\nid="good"\n'),
    ]))


@pytest.mark.parametrize('kind', FORMATS)
@pytest.mark.parametrize('case', MATRIX, ids=lambda row: row['name'])
def test_native_index_syntax_matrix(kind, case):
    source = f'{kind}=""\n{case["prelude"]}\nreason=string({case["expression"]})\n'
    result = convert_with_neighbor(source)
    success = case['compile_rc'] == 0
    assert result.results[0].status == (ConversionStatus.SUCCESS if success else ConversionStatus.FAILURE)
    assert result.results[1].status == ConversionStatus.SUCCESS
    assert [rule.uuid for rule in result.rules] == (['candidate', 'good'] if success else ['good'])
    if not success:
        assert result.results[0].error_message is not None
        assert result.results[0].error_message.startswith(FAILURE + "Unexpected token '['")


@pytest.mark.parametrize('location', ['body', 'condition', 'child', 'appendix'])
@pytest.mark.parametrize('expression', ['"abc"[0]', '["a"][0]', '($v)[0]'])
def test_invalid_index_in_each_entry_point_is_not_a_following_array(location, expression):
    source = f'reason={expression}\n'
    if location == 'condition':
        source = f'COND={expression}==null\nreason="bad"\n'
    if location != 'appendix':
        source = 'JSON=""\n' + source
    if location == 'child':
        source = 'EVENTLOG=""\nid="bad"\nsubformula "s"\n' + source + 'endsubformula\n'
    result = convert_with_neighbor(source, 'folder/appendix.xp' if location == 'appendix' else 'bad')
    assert [row.status for row in result.results] == [ConversionStatus.FAILURE, ConversionStatus.SUCCESS]
    assert result.results[0].error_message is not None
    assert result.results[0].error_message.startswith(FAILURE + "Unexpected token '['")
    assert [rule.uuid for rule in result.rules] == ['good']
    assert result.appendix is None


@pytest.mark.parametrize('kind', FORMATS)
def test_unindexed_literals_arrays_and_arrays_in_arguments_stay_valid(kind):
    source = f'{kind}=""\n$v=["a",[1,true,null]]\nreason=coalesce([1,2],false,null)\n'
    rule = translate_to_vrl(source, None, None).rule_info
    assert rule is not None and rule.body is not None
    body = rule.body
    assert '["a",[1,true,null]]' in body
    assert 'mp_coalesce([[1,2], false, null])' in body
    array_rule = translate_to_vrl(f'{kind}=""\n[1,2]\n', None, None).rule_info
    assert array_rule is not None
    assert array_rule.body == '[1,2]\n'


@pytest.mark.parametrize('kind', FORMATS)
@pytest.mark.parametrize('expression,expected', [
    ('$data["child"][-1]', 'mp_get(."$data", ["child", mp_uminus(1)])'),
    ('$data[false]', 'mp_get(."$data", [false])'),
    ('$data[null]', 'mp_get(."$data", [null])'),
    ('$data[$keys[0]]', 'mp_get(."$data", [mp_get(."$keys", [0])])'),
    ('$data.name[0]', 'mp_get(."$data.name", [0])'),
    ('csv("a,b",",","")[0]', 'mp_get(mp_csv("a,b", ",", ""), [0])'),
    ('coalesce($a,$b)[0]', 'mp_get(mp_coalesce([."$a", ."$b"]), [0])'),
])
def test_common_emitter_for_globals_functions_and_nested_selectors(kind, expression, expected):
    rule = translate_to_vrl(f'{kind}=""\nreason={expression}\n', None, None).rule_info
    assert rule is not None
    assert rule.body == f'."reason" = mp_string({expected})\n'


@pytest.mark.parametrize('kind', FORMATS)
def test_common_emitter_in_condition_child_and_appendix(kind):
    source = f'''{kind}=""
COND=$data[-1]==null
reason=$data[0]
subformula "s"
{kind}=""
COND=$data[false]==null
reason=$data[$keys[0]]
endsubformula
'''
    rule = translate_to_vrl(source, None, None)
    assert rule.rule_info is not None and rule.subformulas is not None
    assert rule.rule_info.condition == 'mp_eq(mp_get(."$data", [mp_uminus(1)]), null)'
    child = rule.subformulas['s'][0]
    assert child.condition == 'mp_eq(mp_get(."$data", [false]), null)'
    assert child.body == '."reason" = mp_string(mp_get(."$data", [mp_get(."$keys", [0])]))\n'
    assert translate_block_to_vrl('reason=$data[-1]\n') == '."reason" = mp_string(mp_get(."$data", [mp_uminus(1)]))\n'


@pytest.mark.parametrize('kind', FORMATS)
def test_root_emission_is_pure_and_reads_event_beside_a_same_name_local(kind):
    source = f'''{kind}=""
$root.name=["local"]
reason=$["root.name"][0]
datafield1=$root.name[0]
datafield2=$['a"b']["c"]
'''
    program = Parser().parse(Lexer().tokenize(source))
    assert program is not None
    ast = program.rule
    prepared = RuleInfo.from_ast(ast, use_local_variables=True)
    assert prepared.body is not None
    before = pickle.dumps(ast)
    assert to_vrl(ast, 0) == to_vrl(ast, 0) == prepared.body
    assert pickle.dumps(ast) == before
    assert 'mp_get(."$root.name", [0])' in prepared.body
    local = '."$root.name"' if kind == 'XML' else 'vrl_tmp_root_name'
    assert f'."datafield1" = mp_string(mp_get({local}, [0]))' in prepared.body
    assert 'mp_get(."$a\\"b", ["c"])' in prepared.body
    root = ast.body.chunks[1].expr.node
    assert root.value.id == '$'
    assert root.path[0].node.value == 'root.name'


def test_xml_lowering_keeps_ordinary_path_for_common_emitter_and_visits_selectors():
    program = Parser().parse(Lexer().tokenize('''XML="root"
reason=$saved[$root["child"]]
datafield1=coalesce([$root["child"]],$saved)[0]
datafield2=$["ordinary"]["a"]["b"]
'''))
    assert program is not None
    ast = program.rule
    lower_xml_rule(ast)
    ordinary = ast.body.chunks[0].expr.node
    assert isinstance(ordinary.value, AstVar) and ordinary.value.id == '$saved'
    assert ordinary.path[0].node.value.name == 'xml_get'
    body = to_vrl(ast, 0)
    assert 'mp_get(."$saved", [mp_xml_get(."$root", ["child","!"])])' in body
    assert 'mp_get(mp_coalesce([[mp_xml_get(."$root", ["child","!"])], ."$saved"]), [0])' in body
    assert 'mp_get(."$ordinary", ["a", "b"])' in body


def test_prepared_xml_root_body_and_condition_can_be_emitted_repeatedly():
    program = Parser().parse(Lexer().tokenize('''XML="root"
COND=$["root"]["child"]=="x"
reason=$["root"]["child"][0]
'''))
    assert program is not None
    ast = program.rule
    prepared = RuleInfo.from_ast(ast)
    before = pickle.dumps(ast)
    assert to_vrl(ast, 0) == to_vrl(ast, 0) == prepared.body
    assert to_vrl(ast.condition, 0) == to_vrl(ast.condition, 0) == prepared.condition
    assert pickle.dumps(ast) == before


def test_index_conflicts_shift_into_valid_index_or_explicit_error_productions():
    table = Parser._lrtable
    # Literal/group/slash guards prevent invalid Index becoming another array statement.
    assert len(table.sr_conflicts) == 47
    assert len(table.rr_conflicts) == 50
    bracket_states = [table.state_descriptions[s] for s,t,d in table.sr_conflicts if t == '[' and d == 'shift']
    assert len(bracket_states) == 6
    assert any('const -> literal . [' in state for state in bracket_states)
    assert any('expr -> ( expr ) . [' in state for state in bracket_states)
    assert any('indexable -> indexable . [ expr ]' in state for state in bracket_states)
    assert any('const -> slash_access . [' in state for state in bracket_states)
    assert Counter(t for s,t,d in table.sr_conflicts)['['] == 6
