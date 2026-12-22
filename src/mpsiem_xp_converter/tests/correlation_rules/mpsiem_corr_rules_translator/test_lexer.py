import json
import pytest

from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator import *
from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator.lexer import Lexer
from paths import FIXTURES_DIR

FIXTURE_MPSIEM_CORR_RULES_FILENAME = FIXTURES_DIR / "mpsiem_corr_rules_full.json"


@pytest.fixture(params=json.load(open(FIXTURE_MPSIEM_CORR_RULES_FILENAME, 'r')))
def mpsiem_corr_rule(request):
    return request.param


def test_valid_parse_current_rules(mpsiem_corr_rule):
    lexer = Lexer()
    tokens = list(lexer.tokenize(mpsiem_corr_rule["mpsiem_condition"]))

    assert len(tokens) > 0


@pytest.mark.parametrize(
    "text, expected",
    [
        # ключевое слово отдельно — распознаётся как оператор
        ("or", [("OR", "or")]),
        ("and", [("AND", "and")]),
        ("not", [("NOT", "not")]),
        # идентификаторы, начинающиеся с ключевого слова — остаются одним ID
        ("orig", [("ID", "orig")]),
        ("original", [("ID", "original")]),
        ("original_filename", [("ID", "original_filename")]),
        ("order", [("ID", "order")]),
        ("android", [("ID", "android")]),
        ("nothing", [("ID", "nothing")]),
        ("notation", [("ID", "notation")]),
    ],
)
def test_keyword_vs_identifier_boundaries(text, expected):
    lexer = Lexer()
    tokens = [(t.type, t.value) for t in lexer.tokenize(text)]
    assert tokens == expected


@pytest.mark.parametrize(
    "expression",
    [
        # or/and/not внутри скобок с идентификаторами, начинающимися на or/original
        "(filename == $object_name or original_filename == $object_name) and legitimacy == $legitimacy_value",
        "(a == x or orig == y) and c == z",
        "original == $x and not order == 1",
        "(not original == $x) or (android == 1)",
    ],
)
def test_parse_conditions_with_keyword_prefix_identifiers(expression):
    ast = parse_correlation_rule_to_ast(expression, table_names=["T"])
    assert ast is not None

