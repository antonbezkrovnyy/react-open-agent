import json
import pytest

from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator import parse_correlation_rule_to_ast
from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator.optimizer import *
from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator.ast import *
from paths import FIXTURES_DIR

OPTIMIZATION_EXAMPLES = FIXTURES_DIR / "optimization_examples.json"


@pytest.fixture(params=json.load(open(OPTIMIZATION_EXAMPLES, 'r')))
def test_exp(request):
    return request.param


def __node_to_string(node):
    return str(node).replace("$", "")


def test_optimizations(test_exp):
    if test_exp.get('separator') is not None:
        return

    if test_exp.get('skip'):
        pytest.skip()

    ast_node = parse_correlation_rule_to_ast(test_exp["source"])
    assert ast_node is not None, f"Expression {test_exp['source']} could not be parsed!"

    dependants = test_exp.get('dependants')
    ast_ids: list[AstId | str] | None = None
    if dependants is not None:
        ast_ids = list(map(lambda x: AstId(x), dependants))

    opt_node = calculate_const_values(ast_node)
    assert __node_to_string(opt_node) == test_exp['result'], \
        f"Expression {test_exp['source']} has incorrect optimization!"
