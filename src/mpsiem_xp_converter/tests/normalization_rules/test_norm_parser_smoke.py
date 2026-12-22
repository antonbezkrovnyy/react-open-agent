# from uu import Error
# import pytest
# import json

# from mpsiem_xp_converter.lib.xp_converter import Lexer, NormParser, ConverterException, NormRule


# @pytest.fixture
# def mpsiem_norm_rules(request):
#     path = request.config.rootdir / 'tests' / 'fixtures' / 'mpsiem_norm_rules.json'
#     norm_rules_content = None
#     with open(path) as f:
#         norm_rules_content = f.read()

#     return json.loads(norm_rules_content)


# def test_norm_parser_existing_mpsiem_norm_rules(mpsiem_norm_rules):
#     for mpsiem_norm_rule in mpsiem_norm_rules:
#         try:
#             lexer = Lexer()
#             parser = NormParser()
#             parsed = parser.parse(lexer.tokenize(mpsiem_norm_rule['code']))
#             if not isinstance(parsed, NormRule):
#                 pytest.fail(f"\nParse empty rule \"{mpsiem_norm_rule['name']}\"")
#         except ConverterException as e:
#             pytest.fail(
#                 f"\nCannot parse rule \"{mpsiem_norm_rule['name']}\" with error: {e}\n========RULE=======\n{mpsiem_norm_rule['code']}",
#                 pytrace=True)
