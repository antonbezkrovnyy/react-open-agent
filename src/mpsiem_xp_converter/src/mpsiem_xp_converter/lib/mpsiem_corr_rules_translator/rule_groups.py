from .ast import *
from .optimizer import *
from .utils.get_ast_id_values import *


class RuleGroup:
    value: AstConst | None
    rules: Union[list[AstExpr | AstTerm], "RuleGroups"]
    skipped: list[AstExpr | AstTerm] = []

    def __init__(self, value: AstConst | None, rules: Union[list[AstExpr | AstTerm], "RuleGroups"] = []):
        self.value = value
        self.rules = rules

    def optimize(self, ast_id: AstId, is_replace_id: bool = True, is_calculate_const_values: bool = True):
        new_rules = []
        if isinstance(self.rules, RuleGroups):
            self.rules.optimize(is_replace_id=is_replace_id, is_calculate_const_values=is_calculate_const_values)
        else:
            for rule in self.rules:
                new_rule = rule
                if is_replace_id and self.value is not None:
                    new_rule = replace_ast_id_with_values(new_rule, values={ast_id.name: self.value})
                if is_calculate_const_values:
                    new_rule = calculate_const_values(new_rule)
                if new_rule is None:
                    continue
                if isinstance(new_rule, AstTerm) and isinstance(new_rule.node, AstConst) \
                        and isinstance(new_rule.node.value, bool):
                    if new_rule.node.value:  # If one rule in group is always True, it means all group is True
                        if len(self.skipped) <= 0:
                            self.skipped = self.rules
                        self.rules = [new_rule]
                        return
                    else:
                        continue

                new_rules.append(new_rule)

            self.rules = new_rules

    def max_distance(self):
        if isinstance(self.rules, list):
            total = 0
            for rule in self.rules:
                total += self.__calc_rule_distance(rule)
            return total
        else:
            return self.rules.max_distance()

    def __eq__(self, other):
        if not isinstance(other, RuleGroup):
            return False
        if isinstance(self.rules, RuleGroups):
            if not isinstance(other.rules, RuleGroups):
                return False
            if self.rules != other.rules:
                return False
        else:
            if not isinstance(other.rules, list):
                return False
            if len(self.rules) != len(other.rules) or str(self.value) != str(other.value):
                return False

            for index, rule in enumerate(self.rules):
                if rule.tree() != other.rules[index].tree():
                    return False

        return True

    def __calc_rule_distance(self, ast: AstExpr | AstTerm) -> int:
        if isinstance(ast, AstTerm) and isinstance(ast.node, AstConst):
            return 0
        elif isinstance(ast, AstExpr):
            if isinstance(ast.op, AstExprConditionOp):
                return self.__calc_rule_distance(ast.lhs_node) + self.__calc_rule_distance(ast.rhs_node)

        return 1


class RuleGroups:
    ast_id: AstId
    rule_group_list: list[RuleGroup]

    def __init__(self, ast_id: AstId) -> None:
        self.ast_id = ast_id
        self.rule_group_list = []

    @classmethod
    def init_full(cls, ast_id: AstId, rule_group_list: list[RuleGroup]) -> "RuleGroups":
        rule_groups = cls(ast_id=ast_id)
        rule_groups.rule_group_list = rule_group_list

        return rule_groups

    def append(self, rule_group: RuleGroup):
        group = self.__get_group_by_value(rule_group.value)
        if group is None:
            self.rule_group_list.append(rule_group)
        elif isinstance(group.rules, RuleGroups) or isinstance(rule_group.rules, RuleGroups):
            raise BaseException("cannot append RuleGroup to nested RuleGroups")
        else:
            group.rules.extend(rule_group.rules)

    def merge(self, other: "RuleGroups"):
        if self.ast_id != other.ast_id:
            raise BaseException(f"ast_id mismatch (current: {self.ast_id}, other: {other.ast_id})")
        for rule_group in other.rule_group_list:
            self.append(rule_group)

    def optimize(self, is_replace_id: bool = True, is_calculate_const_values: bool = True):
        new_rule_group_list = []
        for rule_group in self.rule_group_list:
            rule_group.optimize(self.ast_id, is_replace_id, is_calculate_const_values)
            if isinstance(rule_group.rules, RuleGroups) or len(rule_group.rules) > 0:
                new_rule_group_list.append(rule_group)
        self.rule_group_list = sorted(new_rule_group_list, key=lambda x: x.max_distance(), reverse=True)

    def max_distance(self) -> int:
        rule_group_distance_max = 0
        other_rule_group_distance = 0

        rule_group_list = ([rg for rg in self.rule_group_list if rg.value is not None])

        for index, rule_group in enumerate(rule_group_list):
            rg_distance = rule_group.max_distance() + index + 1
            rule_group_distance_max = rg_distance if rg_distance > rule_group_distance_max else rule_group_distance_max

        other_rule_group = self.__get_group_by_value(searh_value=None)
        if other_rule_group:
            other_rule_group_distance = other_rule_group.max_distance()

        return (rule_group_distance_max + other_rule_group_distance)

    def __get_group_by_value(self, searh_value: AstConst | None) -> RuleGroup | None:
        for group in self.rule_group_list:
            if searh_value is None and group.value is None:
                return group
            if searh_value is not None and group.value is not None and group.value.value == searh_value.value:
                return group
        return None

    def __eq__(self, other) -> bool:
        if not isinstance(other, RuleGroups) or len(self.rule_group_list) != len(other.rule_group_list):
            return False

        for other_rule_group in other.rule_group_list:
            rule_group = self.__get_group_by_value(other_rule_group.value)
            if rule_group is None:
                return False
            if rule_group != other_rule_group:
                return False

        return True


def __split_ast_by_ast_expr_op(
        node: AstExpr | AstTerm | None,
        op: Optional[AstExprConditionOp] = AstExprConditionOp.OR
) -> list | None:
    if node is None:
        return None

    # split -> OR[ AND[ , , ], AND[ , , ]]
    if op is None:
        list_of_or = __split_ast_by_ast_expr_op(node, AstExprConditionOp.OR)
        if list_of_or is None:
            return None
        return [__split_ast_by_ast_expr_op(x, AstExprConditionOp.AND) for x in list_of_or]

    # split by operator (AND|OR) -> [, , ,]
    if isinstance(node, AstExpr) and isinstance(node.op, AstExprConditionOp) and node.op == op \
            and not node.is_negative_logical and not node.is_escaped:
        left_array = __split_ast_by_ast_expr_op(node.lhs_node, op)
        right_array = __split_ast_by_ast_expr_op(node.rhs_node, op)
        if left_array is None or right_array is None:
            return None

        result = [*left_array, *right_array]
        for item in result:
            if item is not None and (isinstance(item, AstExpr) or isinstance(item, AstTerm)):
                item.id = node.id
        return result

    return [node]


def __convert_ast_to_rule_groups(ast: AstExpr | AstTerm, ast_id: AstId) -> RuleGroups:
    rule_groups = RuleGroups(ast_id=ast_id)

    # we need to replace in_list function before getting ast_id values
    replaced_ast = replace_function_in_list(ast, ast_id)
    ast_id_values = get_ast_id_values(replaced_ast, ast_id)
    if ast_id_values is None:
        rule_groups.append(RuleGroup(value=None, rules=[ast]))
    elif len(ast_id_values) == 0:
        rule_groups.append(RuleGroup(value=None, rules=[ast]))
    elif len(ast_id_values) == 1:
        rule_groups.append(RuleGroup(value=ast_id_values[0], rules=[ast]))
    else:
        rebuilded_ast = rebuild_ast_dnf_by_ast_ids(replaced_ast, [ast_id])
        splitted_ast = __split_ast_by_ast_expr_op(rebuilded_ast, AstExprConditionOp.OR)
        if splitted_ast is None:
            raise BaseException("This is should be unavailable case")
        else:
            for ast_part in splitted_ast:
                ast_id_values_from_part = get_ast_id_values(ast_part, ast_id)
                if ast_id_values_from_part is None:
                    rule_groups.append(RuleGroup(value=None, rules=[ast_part]))
                elif len(ast_id_values_from_part) == 0:
                    rule_groups.append(RuleGroup(value=None, rules=[ast_part]))
                elif len(ast_id_values_from_part) == 1:
                    rule_groups.append(RuleGroup(value=ast_id_values_from_part[0], rules=[ast_part]))
                else:
                    # that is the case:  a = 1 and b = 'bb' and a = 2
                    # a variable has 2 values in DNF => than it's always FALSE
                    # print(f"DIFFERENT VALUES OF {ast_id}: {ast_id_values_from_part} for {ast_part}")
                    continue
                    # rule_groups.append(RuleGroup(value=None, rules=[ast_part]))

    return rule_groups


def rule_groups_from_ast_list(ast_id: AstId, ast_list: List[AstExpr | AstTerm]) -> "RuleGroups":
    rule_groups = RuleGroups(ast_id=ast_id)

    for ast in ast_list:
        ast_rule_groups = __convert_ast_to_rule_groups(ast, ast_id)
        rule_groups.merge(ast_rule_groups)

    return rule_groups
