"""Frozen native grammar and VRL goldens verified by the external mpsiem checker."""
import hashlib
import json

import pytest

from mpsiem_xp_converter import (
    ConversionStatus, NormRuleInput, NormRulesInput, convert_norm_rules, dump_norm_rules_to_string,
)
from tools.export_xml_matrix_acceptance import ORACLE, convert_case, expected_event
from tools.xml_access_matrix import build_cases

NATIVE = json.loads(ORACLE.read_text())
CASES = build_cases()


def test_complete_generated_domain_matches_frozen_native_domain():
    names = [case['name'] for case in CASES]
    assert len(names) == len(set(names)) == NATIVE['coverage']['formulas']
    assert set(names) == set(NATIVE['cases'])


@pytest.mark.parametrize('case', CASES, ids=lambda case: case['name'])
def test_native_grammar_and_runtime_verified_vrl(case):
    native = NATIVE['cases'][case['name']]
    assert hashlib.sha256(case['source'].encode()).hexdigest() == native['source_sha256']
    assert hashlib.sha256(case['raw'].encode()).hexdigest() == native['raw_sha256']
    if case.get('appendix'):
        assert hashlib.sha256(case['appendix'].encode()).hexdigest() == native['appendix_sha256']
    if native['compile_rc'] != 0:
        result = convert_norm_rules(NormRulesInput(rules=[
            NormRuleInput(id='bad', name=case['name'], formula=case['source']),
            NormRuleInput(id='good', name='good', formula='JSON=""\nid="good"\n'),
        ]))
        assert [row.status for row in result.results] == [ConversionStatus.FAILURE, ConversionStatus.SUCCESS]
        assert [row.uuid for row in result.rules] == ['good']
        assert result.results[0].error_message is not None
        assert 'ошибка при конвертации правила: ' in result.results[0].error_message
        return
    result = convert_case(case)
    assert all(row.status == ConversionStatus.SUCCESS for row in result.results)
    # A golden is frozen only after complete native output equality in mpsiem.
    # Appendix runtime gaps are retained in the oracle, without a passing golden.
    if 'verified_yaml_sha256' in native:
        assert hashlib.sha256(dump_norm_rules_to_string(result).encode()).hexdigest() == native['verified_yaml_sha256']
    else:
        assert native.get('known_runtime_gap')
    event = expected_event(case, native, NATIVE['observations'])
    encoded = json.dumps(event, ensure_ascii=False, sort_keys=True).encode()
    assert hashlib.sha256(encoded).hexdigest() == native['native_event_sha256']
