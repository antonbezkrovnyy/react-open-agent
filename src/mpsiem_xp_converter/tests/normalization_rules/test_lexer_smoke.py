import pytest
import json

from mpsiem_xp_converter.lib.xp_converter import Lexer, ConverterException
from paths import FIXTURES_DIR


@pytest.fixture
def mpsiem_norm_rules():
    path = FIXTURES_DIR / "mpsiem_norm_rules.json"
    with open(path) as f:
        norm_rules_content = f.read()

    return json.loads(norm_rules_content)


def test_lex_existing_mpsiem_norm_rules(mpsiem_norm_rules):
    for mpsiem_norm_rule in mpsiem_norm_rules:
        try:
            lexer = Lexer()
            lexems = list(lexer.tokenize(mpsiem_norm_rule['code']))
            if len(lexems) == 0:
                pytest.fail(f"\nParse empty rule \"{mpsiem_norm_rule['name']}\"")
        except ConverterException as e:
            pytest.fail(
                f"\nCannot parse rule \"{mpsiem_norm_rule['name']}\" with error: {e}\n{mpsiem_norm_rule['code']}")
