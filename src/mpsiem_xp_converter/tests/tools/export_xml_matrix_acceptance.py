"""Export the complete bounded XML matrix with frozen native answers.

PYTHONPATH=src:tests:tests/tools python tests/tools/export_xml_matrix_acceptance.py OUTPUT_DIR
The native oracle is read-only. Native mismatch cases remain in the export.
"""
import hashlib
import json
from pathlib import Path
import sys

from mpsiem_xp_converter import (
    ConversionStatus, NormRuleInput, NormRulesInput, convert_norm_rules, dump_norm_rules_to_string,
)
from tools.xml_access_matrix import build_cases

ORACLE = Path(__file__).parents[1] / 'fixtures/normalization_rules/xml_access_matrix.json'


def expected_event(case, row, observations):
    if 'expected' not in row:
        return None
    expected = dict(row['expected'])
    for field, indexes in row.get('observations', {}).items():
        labels = case['fields'][field]
        assert len(indexes) == len(labels)
        expected[field] = ''.join(label['label']+'='+observations[index]+'|'
                                  for label, index in zip(labels, indexes))
    return expected


def convert_case(case):
    inputs = [NormRuleInput(id='matrix', name=case['name'], formula=case['source'])]
    if case.get('appendix'):
        inputs.append(NormRuleInput(id='appendix', name='folder/appendix.xp', formula=case['appendix']))
    return convert_norm_rules(NormRulesInput(rules=inputs))


def export(output_dir: Path):
    oracle = json.loads(ORACLE.read_text())
    cases = build_cases()
    assert {c['name'] for c in cases} == set(oracle['cases'])
    output_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for i, case in enumerate(cases):
        row = oracle['cases'][case['name']]
        assert case['source_sha256'] == row['source_sha256']
        assert hashlib.sha256(case['raw'].encode()).hexdigest() == row['raw_sha256']
        expected = expected_event(case, row, oracle['observations'])
        if expected is None:
            continue
        result = convert_case(case)
        assert all(item.status == ConversionStatus.SUCCESS for item in result.results), result.results
        yaml_text = dump_norm_rules_to_string(result)
        target = output_dir / f'{i}.yml'
        target.write_text(yaml_text)
        rows.append(dict(case, expected=expected, yaml_file=target.name,
                         known_runtime_gap=row.get('known_runtime_gap'),
                         vrl_sha256=hashlib.sha256(yaml_text.encode()).hexdigest()))
    (output_dir / 'cases.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2)+'\n')
    return len(rows)


if __name__ == '__main__':
    print(export(Path(sys.argv[1])))
