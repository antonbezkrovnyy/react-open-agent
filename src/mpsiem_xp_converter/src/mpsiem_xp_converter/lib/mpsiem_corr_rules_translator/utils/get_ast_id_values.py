from ..ast import *
from .check_ast_depends_on_ast_id import *


def __is_ast_id(ast, ast_id: AstId | str) -> bool:
    if ast is None or not isinstance(ast, AstTerm) or not isinstance(ast.node, AstId):
        return False
    var_name = ast.node.name
    return isinstance(ast_id, AstId) and var_name == ast_id.name or isinstance(ast_id, str) and var_name == ast_id


def __get_ast_id_value_const(ast) -> AstConst | None:
    if ast is None:
        return None

    if isinstance(ast, AstTerm):
        if isinstance(ast.node, AstConst):
            return AstConst(value=ast.node.get_invariant_value())

        if isinstance(ast.node, AstFunc):
            func = ast.node
            if func.name == "lower" or func.name == "upper":
                if len(func.args) != 1:
                    return None
                const = __get_ast_id_value_const(func.args[0])
                if const is None:
                    return None
                if isinstance(const, AstConst) and isinstance(const.value, str):
                    if func.name == "lower":
                        return AstConst(const.value.lower())
                    else:
                        return AstConst(const.value.upper())
                else:
                    return const

    return None


def __get_ast_id_value_const_array(node) -> list[AstConst]:
    value = __get_ast_id_value_const(node)
    if value is None:
        return []
    return [value]


def __get_ast_id_values(node: AstExpr | AstTerm, ast_id: AstId | str) -> list[AstConst] | None:
    # if node DOES NOT depend on ast_id, return empty array
    if not check_ast_depends_on_ast_id(node, [ast_id]):
        return []

    # Term could not have values:
    # - in_list(..., ast_id)
    # - match(...., ast_id)
    if isinstance(node, AstTerm):
        return None

    if isinstance(node, AstExpr):
        if node.is_negative_logical:
            return None

        if isinstance(node.op, AstExprConditionOp):
            lhs_values = __get_ast_id_values(node.lhs_node, ast_id)
            rhs_values = __get_ast_id_values(node.rhs_node, ast_id)
            if lhs_values is None or rhs_values is None:
                return None
            return [*lhs_values, *rhs_values]

        if isinstance(node.op, AstExprCompareOp):
            lhs = node.lhs_node
            rhs = node.rhs_node

            if node.op == AstExprCompareOp.EQ:
                # ast_id == value
                if __is_ast_id(lhs, ast_id):
                    return __get_ast_id_value_const_array(node.rhs_node)
                # value == ast_id
                if __is_ast_id(rhs, ast_id):
                    return __get_ast_id_value_const_array(node.lhs_node)
                # lower(ast_id) == value
                if isinstance(lhs, AstTerm) and isinstance(lhs.node, AstFunc):
                    func = lhs.node
                    if func.name == "lower" or func.name == "upper":
                        if len(func.args) == 1 and __is_ast_id(func.args[0], ast_id):
                            return __get_ast_id_value_const_array(rhs)
                # value == lower(ast_id)
                if isinstance(rhs, AstTerm) and isinstance(rhs.node, AstFunc):
                    func = rhs.node
                    if func.name == "lower" or func.name == "upper":
                        if len(func.args) == 1 and __is_ast_id(func.args[0], ast_id):
                            return __get_ast_id_value_const_array(lhs)

    return None


def get_ast_id_values(node: AstExpr | AstTerm, ast_id: AstId | str) -> list[AstConst] | None:
    ast_const_list = __get_ast_id_values(node=node, ast_id=ast_id)
    if ast_const_list is None:
        return None

    result_values = []
    result_consts = []
    for ast_const in ast_const_list:
        if ast_const.value not in result_values:
            result_values.append(ast_const.get_invariant_value())
            result_consts.append(ast_const)
    return list(set(result_consts))
