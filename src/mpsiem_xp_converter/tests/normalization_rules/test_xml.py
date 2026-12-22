"""XML lowering and failure isolation; runtime comparison lives in Rust fixtures."""
import hashlib
import json
from pathlib import Path

import pytest
import yaml

from mpsiem_xp_converter import ConversionStatus, NormRuleInput, NormRulesInput, convert_norm_rules
from mpsiem_xp_converter.lib.xp_converter import Lexer, Parser, translate_to_vrl
from mpsiem_xp_converter.lib.xp_converter.ast import AstGrokKind

ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "xml"


@pytest.mark.parametrize("prefix", ["XML", "!XML"])
def test_xml_format_and_condition(prefix):
    source = f"{prefix} = 'Task'\nCOND = $Task[\"A\"][0] == \"x\"\nreason = $Task[\"A\"][0]\n"
    rule = translate_to_vrl(source, "test", "1").rule_info
    assert rule is not None
    assert rule.grok.kind == "XML"
    assert rule.grok.pattern == "Task"
    assert rule.condition == 'mp_eq(mp_xml_get(."$Task", ["A","!"]), "x")'
    assert rule.body == '."reason" = mp_string(mp_xml_get(."$Task", ["A","!"]))\n'


@pytest.mark.parametrize("selector,expected", [
    ('', '["!"]'), ('["child"]', '["child","!"]'),
    ('[("child")][+0]', '[("child"),"!"]'),
    ('["child"][0]', '["child","!"]'),
    ('["child"][-0]', '["child",mp_uminus(0)]'),
    ('["child"][--0]', '["child",mp_uminus(mp_uminus(0))]'),
    ('["item"][not not 1]', '["item",mp_not(mp_not(1))]'),
    ('["item"][1]', '["item",1,"!"]'),
    ('["item"][1-1]', '["item",mp_sub(1, 1)]'),
    ('["item"][false]', '["item",false]'),
    ('["item"][null]', '["item",null]'),
    ('["child"]["!"]', '["child","!"]'),
    ('["child"]["@a"]', '["child","@a"]'),
    ('["@a"][0]', '["@a"]'),
    ('["child"]["!"][0]', '["child","!"]'),
    ('[$key][0]', '[."$key"]'),
    ('[0]', '[]'),
    ('[0][0]', '[]'),
    ('[$key]', '[."$key"]'),
    ('[lower("CHILD")]', '[mp_lower("CHILD")]'),
    ('["ch"+"ild"]', '[mp_add("ch", "ild")]'),
    ('[$key]["leaf"]', '[."$key","leaf","!"]'),
])
def test_static_and_dynamic_xml_paths(selector, expected):
    rule = translate_to_vrl("XML='root'\nreason=$root" + selector + "\n", None, None)
    assert rule.rule_info is not None
    assert rule.rule_info.body == f'."reason" = mp_string(mp_xml_get(."$root", {expected}))\n'


@pytest.mark.parametrize("pattern,expression,expected", [
    ('', '$root["child"]', 'mp_get(."$root", ["child"])'),
    ('root.child', '$root["child"]', 'mp_xml_get(."$root", ["child","!"])'),
    ('root', '$root.child', '."$root.child"'),
    ('root', '$["root"]["child"]', 'mp_xml_get(."$root", ["child","!"])'),
    ('root', '$[\'a"b\']', '."$a\\"b"'),
    ('root', 'json(\'{"a":"x"}\')["a"]', 'mp_get(mp_json("{\\"a\\":\\"x\\"}"), ["a"])'),
])
def test_binding_is_format_local(pattern, expression, expected):
    rule = translate_to_vrl(f"XML='{pattern}'\nreason={expression}\n", None, None)
    assert rule.rule_info is not None
    assert rule.rule_info.body == f'."reason" = mp_string({expected})\n'


def test_saved_nodes_and_overwritten_binding_keep_native_kind():
    source = '''XML='root'
$key="item"
$n=$root[$key]
reason=$n["!"]
$root="scalar"
datafield1=$root
'''
    rule = translate_to_vrl(source, None, None).rule_info
    assert rule is not None and rule.body is not None
    body = rule.body
    assert '."$n" = mp_xml_get(."$root", [."$key"])' in body
    assert '."reason" = mp_string(mp_get(."$n", ["!"]))' in body
    assert '."datafield1" = mp_string(mp_xml_get(."$root", ["!"]))' in body
    assert "vrl_tmp" not in body


@pytest.mark.parametrize("expression,reason", [
    ('$Task[9223372036854775808]', 'XML: целочисленный литерал вне диапазона i64'),
])
def test_xml_failure_isolated_from_working_parent(expression, reason):
    bad = f'''EVENTLOG='EventID="4698"'
submessage("XML","child",$Data["TaskContent"])
subformula "child"
XML='Task'
reason={expression}
endsubformula
id="bad"
'''
    result = convert_norm_rules(NormRulesInput(rules=[
        NormRuleInput(id="bad", name="bad", formula=bad),
        NormRuleInput(id="good", name="good", formula="JSON=''\nid=\"good\"\n"),
    ]))
    assert [row.status for row in result.results] == [ConversionStatus.FAILURE, ConversionStatus.SUCCESS]
    assert result.results[0].error_message == "Возникла ошибка при конвертации правила: " + reason
    assert [row.uuid for row in result.rules] == ["good"]


@pytest.mark.parametrize("pattern", ['root/child', 'root[0]', 'root child', 'root=true other', 'true', 'root=9223372036854775808'])
def test_invalid_xml_pattern_rejected(pattern):
    result = convert_norm_rules(NormRulesInput(rules=[NormRuleInput(
        id="bad", name="bad", formula=f"XML='{pattern}'\nid=\"bad\"\n")]))
    assert result.results[0].status == ConversionStatus.FAILURE
    assert result.results[0].error_message is not None
    assert result.results[0].error_message.endswith('Неподдерживаемая форматная строка XML')


def test_input_provenance_is_immutable():
    manifest = json.loads((ROOT / "manifest.json").read_text())
    for path, digest in manifest["files"].items():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest
    assert hashlib.sha256((ROOT / "native.json").read_bytes()).hexdigest() == manifest["native_sha256"]


def test_format_continuation_conflicts_preserve_xml_and_eventlog_decisions():
    table = Parser._lrtable
    # Literal/grouped/slash Index guards shift continuations; format decisions stay unchanged.
    assert len(table.sr_conflicts) == 47
    assert len(table.rr_conflicts) == 50
    xml = [(state, decision) for state, token, decision in table.sr_conflicts if token == 'XML']
    eventlog = [(state, decision) for state, token, decision in table.sr_conflicts if token == 'EVENTLOG']
    assert xml == eventlog == [(3, 'shift')]
