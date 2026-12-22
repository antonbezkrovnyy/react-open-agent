from .ast import *
from .rule_groups import *


def __get_ast_id_names(ast: AstExpr | AstTerm) -> list[str]:
    result = []

    if isinstance(ast, AstTerm):
        if isinstance(ast.node, AstId):
            return [ast.node.name]
        if isinstance(ast.node, AstFunc):
            for arg in ast.node.args:
                result.extend(__get_ast_id_names(arg))
        if isinstance(ast.node, AstArray):
            for item in ast.node.items:
                result.extend(__get_ast_id_names(item))

    if isinstance(ast, AstExpr):
        result.extend(__get_ast_id_names(ast.lhs_node))
        result.extend(__get_ast_id_names(ast.rhs_node))

    return list(set(result)) if len(result) > 0 else result


def __get_ast_id_names_from_list(ast_list: list[AstExpr | AstTerm]) -> list[str]:
    result = []
    for ast in ast_list:
        result.extend(__get_ast_id_names(ast))
    return list(set(result)) if len(result) > 0 else result


def build_nested_rule_groups(rule_groups: RuleGroups, deep_count: int = 1) -> RuleGroups:
    for index, rule_group in enumerate(rule_groups.rule_group_list):
        if isinstance(rule_group.rules, RuleGroups):
            continue

        current_max_distance = rule_group.max_distance()
        ast_list = rule_group.rules

        rg_with_distances = []
        ast_id_name_list = __get_ast_id_names_from_list(ast_list=ast_list)
        for ast_id_name in ast_id_name_list:
            rg = rule_groups_from_ast_list(ast_id=AstId(name=ast_id_name), ast_list=ast_list)
            rg.optimize()
            rg_max_distance = rg.max_distance()
            if rg_max_distance < current_max_distance:
                rg_with_distances.append((rg_max_distance, ast_id_name, rg))
            rg_with_distances = sorted(rg_with_distances, key=lambda x: x[0], reverse=False)

        if len(rg_with_distances) > 0:
            _, ast_id_name, rule_groups_chosen = rg_with_distances[0]
            if deep_count > 0:
                rule_groups_chosen = build_nested_rule_groups(rule_groups_chosen, deep_count - 1)
            rule_groups.rule_group_list[index].rules = rule_groups_chosen

    return rule_groups
