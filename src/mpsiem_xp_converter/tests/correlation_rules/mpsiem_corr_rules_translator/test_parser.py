import json
import pytest

from mpsiem_xp_converter.converter import _build_correlation_macro_filter_functions as build_filter_functions
from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator import parse_correlation_rule_to_ast
from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator.ast import *
from mpsiem_xp_converter.models import MacroArgumentInput, MacroInput


from paths import FIXTURES_DIR

FIXTURE_MPSIEM_CORR_RULES_FILENAME = FIXTURES_DIR / "mpsiem_corr_rules_full.json"
FIXTURE_MPSIEM_MACROSES_FILENAME = FIXTURES_DIR / "mpsiem_macros_full.json"


@pytest.fixture(params=json.load(open(FIXTURE_MPSIEM_CORR_RULES_FILENAME, 'r')))
def mpsiem_corr_rule(request):
    return request.param


@pytest.fixture
def filter_functions():
    macros_list = []
    with open(FIXTURE_MPSIEM_MACROSES_FILENAME, "r") as file:
        macros_list_json = json.load(file)
        for raw in macros_list_json:
            arguments = []
            for arg in raw['arguments']:
                arguments.append(
                    MacroArgumentInput(
                        index=arg['index'],
                        name=arg['name'],
                        type=arg['type'],
                        default_value=arg['default_value'],
                    )
                )
            macros_list.append(
                MacroInput(
                    id=raw['id'],
                    name=raw['name'],
                    formula=raw['formula'],
                    arguments=arguments
                )
            )

    return build_filter_functions(macros_list)


def test_valid_parse_current_rules(mpsiem_corr_rule, filter_functions):
    ast = parse_correlation_rule_to_ast(mpsiem_corr_rule["mpsiem_condition"], filter_functions)
    if ast is None:
        pytest.fail("converted to empty rule")
    elif isinstance(ast, AstTerm) and isinstance(ast.node, AstConst) and isinstance(ast.node.value, bool) and ast.node.value:
        pytest.fail("converted to always true rule")
