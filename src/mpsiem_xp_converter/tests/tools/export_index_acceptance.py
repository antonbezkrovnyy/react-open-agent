"""Export ordinary Index consumer cases; does not run or rewrite the native oracle.

PYTHONPATH=src:tests:tests/tools python tests/tools/export_index_acceptance.py OUTPUT_DIR
Run export_xml_acceptance.py into the same directory for original 4698/4702 cases.
"""
import json
from pathlib import Path
import sys

from mpsiem_xp_converter import NormRuleInput
from export_xml_acceptance import convert

MATRIX = Path(__file__).parents[1] / 'fixtures/normalization_rules/index_syntax.json'
FORMATS = {
    'TEXT': ('probe', 'probe'),
    'JSON': ('', '{}'),
    'TABULAR': ('', '{}'),
    'EVENTLOG': ('', '{"Event":{"System":{}}}'),
    'XML': ('', '<root/>'),
}


def export(output_dir: Path):
    output_dir.mkdir(parents=True, exist_ok=True)
    cases = []
    for kind, (pattern, raw) in FORMATS.items():
        for row in json.loads(MATRIX.read_text())['cases']:
            if row['compile_rc'] != 0:
                continue
            expr = row['expression']
            source = f'''{kind}='{pattern}'
time="2026-11-11T00:00:00Z"
id="index"
{row['prelude']}
datafield1={expr}
datafield2=string(({expr})==null)
'''
            value = row['expected_value']
            expected = {'id': 'index', 'time': '2026-11-11T00:00:00.000Z', 'datafield2': row['expected_is_null']}
            if value is not None:
                expected['datafield1'] = value
            cases.append({'name': kind + '/' + row['name'], 'source': source,
                          'rules': convert([NormRuleInput(id='index', name='index', formula=source)]),
                          'raw': raw, 'mime': kind, 'expected': expected,
                          'typed_expected': {'datafield1': value}})
        source = f'''{kind}='{pattern}'
time="2026-11-11T00:00:00Z"
id="types"
$v=json('{{"object":{{"k":"v"}},"array":[1,true,{{"k":"v"}}],"integer":7,"boolean":true}}')
probe_object=$v["object"]
probe_array=$v["array"]
probe_int=$v["integer"]
probe_bool=$v["boolean"]
probe_nested=$v["array"][2]["k"]
probe_missing=$v["missing"]
probe_negative=$v["array"][-1]
probe_bool_selector=$v["array"][false]
probe_null_selector=$v["array"][null]
probe_object_index=$v[0]
probe_function=json('{{"k":"v"}}')["k"]
probe_coalesce=coalesce($v,null)["array"][1]
'''
        cases.append({'name': kind + '/types', 'source': source,
                      'rules': convert([NormRuleInput(id='types', name='types', formula=source)]),
                      'raw': raw, 'mime': kind,
                      'typed_expected': {'probe_object': {'k': 'v'}, 'probe_array': [1, True, {'k': 'v'}],
                                         'probe_int': 7, 'probe_bool': True, 'probe_nested': 'v',
                                         'probe_missing': None, 'probe_negative': None,
                                         'probe_bool_selector': None, 'probe_null_selector': None,
                                         'probe_object_index': None, 'probe_function': 'v',
                                         'probe_coalesce': True}})
    source = '''JSON=''
COND=$source[-1]==null and $source[false]==null
time="2026-11-11T00:00:00Z"
id="entrypoints"
$root=["local"]
reason=$["root"][0]
datafield1=$root[0]
datafield2=$source[0]
'''
    appendix = 'datafield10=csv("appendix,ok",",","")[0]\n'
    cases.append({'name': 'JSON/condition-root-local-appendix', 'source': source, 'appendix': appendix,
                  'rules': convert([NormRuleInput(id='entrypoints', name='entrypoints', formula=source),
                                    NormRuleInput(id='appendix', name='folder/appendix.xp', formula=appendix)]),
                  'raw': '{"source":["a","b"],"root":["event"]}', 'mime': 'JSON',
                  'expected': {'id': 'entrypoints', 'time': '2026-11-11T00:00:00.000Z',
                               'reason': 'event', 'datafield1': 'local', 'datafield2': 'a',
                               'datafield10': 'appendix'},
                  'typed_expected': {'reason': 'event', 'datafield1': 'local', 'datafield2': 'a'}})
    (output_dir / 'ordinary.json').write_text(json.dumps(cases, ensure_ascii=False, indent=2) + '\n')
    return len(cases)


if __name__ == '__main__':
    print(export(Path(sys.argv[1])))
