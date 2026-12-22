"""Export fresh slash YAML with saved native expected events; never rerun native.

PYTHONPATH=src:tests:tests/tools python tests/tools/export_xml_slash_acceptance.py OUTPUT_DIR
"""
import json
from pathlib import Path
import sys

from mpsiem_xp_converter import NormRuleInput
from export_xml_acceptance import convert

MATRIX = Path(__file__).parents[1] / 'fixtures/normalization_rules/xml_slash_syntax.json'
AUDIT = MATRIX.with_name('xml_slash_audit.json')
FORMATS = {
    'TEXT': ('probe', 'probe'), 'JSON': ('', '{}'), 'TABULAR': ('', '{}'),
    'EVENTLOG': ('', '{"Event":{"System":{}}}'), 'XML': ('', '<root/>'),
}
TIME = '2017-10-18T12:00:00.000Z'


def export(output_dir: Path):
    output_dir.mkdir(parents=True, exist_ok=True)
    cases = []

    def add(name, source, raw, mime, expected, *, appendix=None, typed_expected=None):
        inputs = [NormRuleInput(id='slash', name=name, formula=source)]
        if appendix is not None:
            inputs.append(NormRuleInput(id='appendix', name='folder/appendix.xp', formula=appendix))
        cases.append({'name': name, 'source': source, 'raw': raw, 'mime': mime,
                      'rules': convert(inputs), 'expected': expected,
                      'typed_expected': typed_expected or {}})

    for row in json.loads(MATRIX.read_text())['cases'] + json.loads(AUDIT.read_text())['cases']:
        if row['compile_rc'] != 0:
            continue
        source = row['formula']
        add(row['name'], source, row['raw'], row.get('mime', source.split('=', 1)[0].strip()), row['expected'])
        if row['name'] == 'manual_mixed':
            bracket = source.replace('$user/phoneNumbers/number/1/@type', '$user["phoneNumbers"]["number"][1]["@type"]')
            bracket = bracket.replace('$user/phoneNumbers/number/1', '$user["phoneNumbers"]["number"][1]')
            add('manual_bracket_equivalent', bracket, row['raw'], 'XML', row['expected'])

    # These values are also asserted before output-field casting, which could
    # otherwise conceal lost object/array/int/bool types in string datafields.
    for kind, (pattern, raw) in FORMATS.items():
        source = f'''{kind}='{pattern}'
time="2017-10-18T12:00:00Z"
$v=json('{{"object":{{"k":"v"}},"array":[1,true,{{"k":"v"}}],"integer":7,"boolean":true}}')
probe_object=$v/object
probe_array=$v/array
probe_int=$v/integer
probe_bool=$v/boolean
probe_nested=$v/array[2]/k
probe_missing=$v/missing
probe_null_selector=$v[null]
'''
        add(kind + '/typed', source, raw, kind,
            {'time': TIME, 'probe_int': '7', 'probe_bool': 'true', 'probe_nested': 'v'}, typed_expected={
            'probe_object': {'k': 'v'}, 'probe_array': [1, True, {'k': 'v'}],
            'probe_int': 7, 'probe_bool': True, 'probe_nested': 'v',
            'probe_missing': None, 'probe_null_selector': None,
        })

    # Appendix runs after output-field conversion: its assigned event variables
    # remain in the output. Pin this existing behavior with a bracket equivalent.
    for name, path in [('appendix', '$v/a/1'), ('appendix-bracket-equivalent', '$v["a"][1]')]:
        add(name, 'JSON=""\ntime="2017-10-18T12:00:00Z"\n', '{}', 'JSON',
            {'time': TIME, 'datafield1': 'second', '$v': {'a': ['first', 'second']}},
            appendix='$v=json(\'{"a":["first","second"]}\')\ndatafield1=' + path + '\n')
    add('condition-no-match', 'XML="root"\nCOND=$root/child=="different"\ntime="2017-10-18T12:00:00Z"\n',
        '<root><child>7</child></root>', 'XML', {'_tag': ['unparsed']})

    add('JSON-parent-XML-child', '''JSON=""
time="2017-10-18T12:00:00Z"
datafield1=$root/child
submessage("XML","s","<root><child>xml</child></root>")
subformula "s"
XML="root"
datafield2=$root/child
endsubformula
''', '{"root":{"child":"json"}}', 'JSON', {'time': TIME, 'datafield1': 'json', 'datafield2': 'xml'})
    add('XML-parent-JSON-child', '''XML="root"
time="2017-10-18T12:00:00Z"
datafield1=$root/child
submessage("JSON","s",'{"root":{"child":"json"}}')
subformula "s"
JSON=""
datafield2=$root/child
endsubformula
''', '<root><child>xml</child></root>', 'XML', {'time': TIME, 'datafield1': 'xml', 'datafield2': 'json'})
    add('XML-independent-bindings', '''XML="root"
time="2017-10-18T12:00:00Z"
datafield1=$root/child
submessage("XML","s","<other><child>other</child></other>")
subformula "s"
XML="other"
datafield2=$other/child
probe_ordinary=$root/child
endsubformula
''', '<root><child>root</child></root>', 'XML', {'time': TIME, 'datafield1': 'root', 'datafield2': 'other'},
        typed_expected={'probe_ordinary': {'!': 'root'}})
    add('saved-overwritten', '''XML="root"
time="2017-10-18T12:00:00Z"
$key="item"
$saved=$root[$key]
probe_saved=$saved/1
datafield1=$saved[1]["!"]
$root="replacement"
datafield2=$root/child
''', '<root><item>first</item><item>second</item></root>', 'XML', {'time': TIME, 'datafield1': 'second'},
        typed_expected={'probe_saved': {'!': 'second'}, 'datafield2': None})

    (output_dir / 'slash.json').write_text(json.dumps(cases, ensure_ascii=False, indent=2) + '\n')
    return len(cases)


if __name__ == '__main__':
    print(export(Path(sys.argv[1])))
