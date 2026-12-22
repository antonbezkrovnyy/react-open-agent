from math import log

import pytest
import yaml

from mpsiem_xp_converter.lib.xp_converter import *
from paths import FIXTURES_DIR


TEST_NORM_RULES = FIXTURES_DIR / "normalization_rules" / "test_norm_rules.yml"


@pytest.fixture()
def xp_norm_rules():
    with open(TEST_NORM_RULES, 'r') as f:
        _norm_rules = yaml.safe_load(f)["rules"]
        return _norm_rules


def __match_rule(expected_rule_info, actual_rule_info: RuleInfo, uuid: str):
    assert expected_rule_info["grok"]["kind"] == actual_rule_info.grok.kind, \
        f"Kind of the rule dose not match: ({uuid})!"
    assert expected_rule_info["grok"]["pattern"] == actual_rule_info.grok.pattern, \
        f"Pattern of the rule dose not match: ({uuid})!"
    assert expected_rule_info["condition"] == actual_rule_info.condition, \
        f"Condition of the rule does not match: ({uuid})!"
    assert expected_rule_info["body"] == actual_rule_info.body, \
        f"Body of the rule does not match: ({uuid})!"


def test_normalization(xp_norm_rules):
    for xp_rule in xp_norm_rules:
        uuid = xp_rule["id"]
        name = xp_rule["name"]

        # formula_file: the formula is taken from a fixture file (path relative to FIXTURES_DIR)
        if "formula_file" in xp_rule:
            formula = (FIXTURES_DIR / xp_rule["formula_file"]).read_text(encoding="utf-8")
        else:
            formula = xp_rule["formula"]

        vrl_rule = translate_to_vrl(formula, xp_rule["name"], xp_rule["id"])
        assert vrl_rule is not None, f"Could not translate normalization rule to vrl '{uuid}'!"
        assert vrl_rule.rule_info is not None, f"Could not translate normalization rule to vrl '{uuid}'!"
        assert uuid == vrl_rule.uuid, f"UUID of the rule should match '{uuid}'!"
        assert name == vrl_rule.name, f"Name of the rule should match '{name}'!"

        expected_rule = xp_rule["expected_rule"]

        __match_rule(expected_rule["rule_info"], vrl_rule.rule_info, uuid)

        expected_subformulas = expected_rule["subformulas"]
        if expected_subformulas is None:
            assert vrl_rule.subformulas is None, f"Rule should not contain subformulas '{uuid}'!"
        else:
            assert vrl_rule.subformulas is not None, f"Rule should contain subformulas '{uuid}'!"
            assert set(vrl_rule.subformulas) == set(expected_subformulas), \
                f"Subformula names of the rule do not match '{uuid}'!"

            for subformula_name, expected_descriptions in expected_subformulas.items():
                vrl_descriptions = vrl_rule.subformulas[subformula_name]
                assert len(vrl_descriptions) == len(expected_descriptions), \
                    f"Rule should contain {len(expected_descriptions)} subformulas '{subformula_name}' in '{uuid}'!"
                for expected_description, vrl_description in zip(expected_descriptions, vrl_descriptions):
                    __match_rule(expected_description, vrl_description, f"{uuid}: {subformula_name}")
