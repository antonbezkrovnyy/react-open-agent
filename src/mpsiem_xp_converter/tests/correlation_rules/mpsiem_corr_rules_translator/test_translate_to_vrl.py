import pytest

from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator import *
from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator.ast import *


def __translate_to_vrl(expression):
    lexer = Lexer()
    parser = Parser()
    ast = parser.parse(lexer.tokenize(expression))
    vrl = translate_to_vrl(ast)
    return vrl


@pytest.fixture
def xp_expressions():
    return [
        ('"(?i)\\d"', '"(?i)\\\\d"'),
        ('"(?i)\\\\bpython(\\d)?\\\\b\\ +-c\\\\b"', '"(?i)\\\\bpython(\\\\d)?\\\\b\\\\ +-c\\\\b"'),
        ('event_src.title', '."event_src_title"'),
        ('123', '123'),
        ('null', 'null'),
        ('true', 'true'),
        ('false', 'false'),
    ]


def test_xp_to_vrl_convertions(xp_expressions):
    for exp, vrl in xp_expressions:
        code = __translate_to_vrl(exp)
        assert code == vrl, f"Expression should be {vrl}"
