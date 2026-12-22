import pytest

from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator import *
from mpsiem_xp_converter.lib.mpsiem_corr_rules_translator.ast import *


def __print_rule_groups(rule_groups: RuleGroups):
    print(f"switch({rule_groups.ast_id}) " + "{")
    for rule_group_list in rule_groups.rule_group_list:
        print(f" {rule_group_list.value}:")
        if isinstance(rule_group_list.rules, list):
            for rule in rule_group_list.rules:
                print(f"    {rule}")
        else:
            __print_rule_groups(rule_group_list.rules)
    print("}")


def __rule_to_ast(rule):
    return parse_correlation_rule_to_ast(rule=rule, is_calculate_const_values=False)


@pytest.mark.parametrize("ast_id, rule_list, expected", [
    (
        AstId("node"),
        [
            "node == '1'"
        ],
        [
            {
                "value": AstConst(value="\"1\""),
                "rules": [__rule_to_ast("true")]
            },
        ]
    ),
    (
        AstId("node"),
        [
            "other == '1'"
        ],
        [
            {
                "value": None,
                "rules": [__rule_to_ast("other == '1'")]
            },
        ]
    ),
    (
        AstId("node"),
        [
            "(node == '1' or node =='2' or action == 2) and action == 1"
        ],
        [
            {
                "value": AstConst(value="\"1\""),
                "rules": [
                    __rule_to_ast("action == 1")
                ]
            },
            {
                "value": AstConst(value="\"2\""),
                "rules": [
                    __rule_to_ast("action == 1")
                ]
            },
            {
                "value": None,
                "rules": [
                    __rule_to_ast("action == 2 and action == 1")
                ]
            },
        ]
    ),
    (
        AstId("node"),
        [
            "node == '1' and action == 2",
            "node == '2' and action == 2",
            "(node == '1' or node =='2' or action == 2) and action == 1",
            "action == 3",
        ],
        [
            {
                "value": AstConst(value="\"1\""),
                "rules": [
                    __rule_to_ast("action == 2"),
                    __rule_to_ast("action == 1"),
                ]
            },
            {
                "value": AstConst(value="\"2\""),
                "rules": [
                    __rule_to_ast("action == 2"),
                    __rule_to_ast("action == 1"),
                ]
            },
            {
                "value": None,
                "rules": [
                    __rule_to_ast("action == 2 and action == 1"),
                    __rule_to_ast("action == 3"),
                ]
            },
        ]
    ),
    (
        AstId("node"),
        [
            "node == '1' and true",
            "node == '2' and true",
            "(node == '1' or node =='2' or action == 2) and action == 3",
        ],
        [
            {
                "value": AstConst(value="\"1\""),
                "rules": [
                    __rule_to_ast("true"),
                ]
            },
            {
                "value": AstConst(value="\"2\""),
                "rules": [
                    __rule_to_ast("true"),
                ]
            },
            {
                "value": None,
                "rules": [
                    __rule_to_ast("action == 2 and action == 3"),
                ]
            },
        ]
    ),
    (
        AstId("node"),
        [
            "node == '1' and false",
            "node == '2' and false",
            "(node == '1' or node =='2' or action == 2) and false",
        ],
        [
        ]
    ),
    (
        AstId("node"),
        [
            "(node == '1' or in_list([var1, var2], node)) and action == 1",
        ],
        [
            {
                "value": None,
                "rules": [
                    __rule_to_ast("(node == '1' or in_list([var1, var2], node)) and action == 1"),
                ]
            }
        ]
    ),
    (
        AstId("node"),
        [
            "node == '4' and b == 'bb' and in_list(['2','4'], node)",
        ],
        [
            {
                "value": AstConst(value="\"4\""),
                "rules": [
                    __rule_to_ast("b == 'bb'"),
                ]
            }
        ]
    ),
])
def test_rule_groups(ast_id: AstId, rule_list: str, expected: list[Any]):
    ast_list = [__rule_to_ast(rule) for rule in rule_list]
    ast_list = [ast for ast in ast_list if ast is not None]

    rule_groups = rule_groups_from_ast_list(ast_id=ast_id, ast_list=ast_list)
    rule_groups.optimize()

    expected_rule_groups = RuleGroups.init_full(
        ast_id=ast_id,
        rule_group_list=[RuleGroup(value=r["value"], rules=r["rules"]) for r in expected]
    )

    if rule_groups != expected_rule_groups:
        print("PROVIDED:")
        __print_rule_groups(rule_groups)
        print("EXPECTED:")
        __print_rule_groups(expected_rule_groups)
        pytest.fail(f"not equal groups")
