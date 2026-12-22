import json
import pytest

from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator import parse_correlation_rule_to_ast
from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator.optimizer import *
from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator.ast import *
from paths import FIXTURES_DIR

DNF_CONVERTION_EXAMPLES = FIXTURES_DIR / "dnf_convertion_examples.json"


@pytest.fixture(params=json.load(open(DNF_CONVERTION_EXAMPLES, 'r')))
def test_exp(request):
    return request.param


def __node_to_string(node):
    return str(node).replace("$", "")


def test_rebuld_ast_dnf_by_id(test_exp):
    ast_node = parse_correlation_rule_to_ast(test_exp["source"])
    assert ast_node is not None, f"Expression {test_exp['source']} could not be parsed!"

    dependants = test_exp.get('dependants')
    ast_ids: list[AstId | str] | None = None
    if dependants is not None:
        ast_ids = list(map(lambda x: AstId(x), dependants))

    dnf_node = rebuild_ast_dnf_by_ast_ids(ast_node, ast_ids)
    assert __node_to_string(dnf_node) == test_exp['result'], f"Expression {test_exp['source']} has incorrect DNF!"
