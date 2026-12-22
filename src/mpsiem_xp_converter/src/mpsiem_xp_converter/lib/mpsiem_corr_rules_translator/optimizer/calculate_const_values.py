from typing import Optional
from ..ast import *


def __is_null(ast) -> bool:
    return isinstance(ast, AstTerm) and isinstance(ast.node, AstConst) and ast.node.value is None


def __try_direct_calculate_ast_term(ast) -> Optional[bool]:
    if isinstance(ast, AstTerm) and isinstance(ast.node, AstConst) and isinstance(ast.node.value, bool):
        term_bool = ast.node.value
        if ast.is_negative_logical:
            term_bool = not term_bool

        return term_bool

    return None


def __calclulate_const_for_term(ast: AstTerm) -> AstTerm:
    if isinstance(ast.node, AstTableFunc):
        return ast

    if isinstance(ast.node, AstFunc):
        func = ast.node
        if func.name in ("lower", "upper"):
            arg = func.args[0]
            if isinstance(arg, AstTerm) and isinstance(arg.node, AstConst):
                value = arg.node.get_invariant_value()
                if value is None:
                    return AstTerm(node=AstConst(None), is_negative_logical=ast.is_negative_logical)
                elif isinstance(value, str):
                    if func.name == "lower":
                        return AstTerm(node=AstConst(value.lower()), is_negative_logical=ast.is_negative_logical)
                    elif func.name == "upper":
                        return AstTerm(node=AstConst(value.upper()), is_negative_logical=ast.is_negative_logical)
                else:  # lower(2) => 2  || lower(false) => false
                    return AstTerm(node=arg.node, is_negative_logical=ast.is_negative_logical)
        elif func.name == "in_list" and len(func.args) == 2:
            arg_list = func.args[0]
            arg_value = func.args[1]
            if isinstance(arg_list, AstTerm) and isinstance(arg_list.node, AstArray) and \
                    isinstance(arg_value, AstTerm) and isinstance(arg_value.node, AstConst):
                include_non_constant = False
                arg_list_vals = []
                for item in arg_list.node.items:
                    arg_list_item = calculate_const_values(item)
                    if isinstance(arg_list_item, AstTerm) and isinstance(arg_list_item.node, AstConst):
                        arg_list_vals.append(arg_list_item.node.get_invariant_value())
                    else:
                        include_non_constant = True
                result = arg_value.node.get_invariant_value() in arg_list_vals
                if result or (not result and not include_non_constant):
                    return AstTerm(node=AstConst(result), is_negative_logical=ast.is_negative_logical)

        const_args = [calculate_const_values(arg) for arg in func.args]
        return AstTerm(node=AstFunc(func.name, const_args),
                       is_negative=ast.is_negative,
                       is_negative_logical=ast.is_negative_logical,
                       is_escaped=ast.is_escaped)

    if isinstance(ast.node, AstArray):
        const_items = [calculate_const_values(item) for item in ast.node.items]
        return AstTerm(node=AstArray(const_items),
                       is_negative=ast.is_negative,
                       is_negative_logical=ast.is_negative_logical,
                       is_escaped=ast.is_escaped)
    return ast


def __calclulate_const_for_condition_op(ast: AstExpr):
    lhs_node = calculate_const_values(ast.lhs_node)
    rhs_node = calculate_const_values(ast.rhs_node)

    lhs_node_bool_value = __try_direct_calculate_ast_term(lhs_node)
    rhs_node_bool_value = __try_direct_calculate_ast_term(rhs_node)
    if lhs_node_bool_value is None and rhs_node_bool_value is None:
        return AstExpr(lhs_node, ast.op, rhs_node, ast.is_negative, ast.is_negative_logical, ast.is_escaped)

    if ast.op == AstExprConditionOp.OR:
        if lhs_node_bool_value is not None and lhs_node_bool_value == False:
            if ast.is_negative_logical:
                rhs_node.set_negative_logical()
            return rhs_node
        elif rhs_node_bool_value is not None and rhs_node_bool_value == False:
            if ast.is_negative_logical:
                lhs_node.set_negative_logical()
            return lhs_node
        elif rhs_node_bool_value or lhs_node_bool_value:
            return AstTerm(node=AstConst(True), is_negative_logical=ast.is_negative_logical)
    elif ast.op == AstExprConditionOp.AND:
        if lhs_node_bool_value:
            if ast.is_negative_logical:
                rhs_node.set_negative_logical()
            return rhs_node
        elif rhs_node_bool_value:
            if ast.is_negative_logical:
                lhs_node.set_negative_logical()
            return lhs_node
        elif rhs_node_bool_value == False or lhs_node_bool_value == False:
            return AstTerm(node=AstConst(False), is_negative_logical=ast.is_negative_logical)

    return ast


def __calclulate_const_for_compare_op(ast: AstExpr):
    lhs_node = calculate_const_values(ast.lhs_node)
    rhs_node = calculate_const_values(ast.rhs_node)

    if ast.op == AstExprCompareOp.EQ:
        # null == null => TRUE
        if __is_null(lhs_node) and __is_null(rhs_node):
            return AstTerm(node=AstConst(True if not ast.is_negative_logical else False))

        # null == value || value == null => FALSE
        if __is_null(lhs_node) and isinstance(rhs_node, AstTerm) and isinstance(rhs_node.node, AstConst) or \
           __is_null(rhs_node) and isinstance(lhs_node, AstTerm) and isinstance(lhs_node.node, AstConst):
            return AstTerm(node=AstConst(False if not ast.is_negative_logical else True))

        # const == const
        if isinstance(lhs_node, AstTerm) and isinstance(lhs_node.node, AstConst) \
                and isinstance(rhs_node, AstTerm) and isinstance(rhs_node.node, AstConst):
            lhs_value = lhs_node.node.get_invariant_value()
            rhs_value = rhs_node.node.get_invariant_value()
            if isinstance(lhs_value, type(rhs_value)):
                result = lhs_value == rhs_value
                return AstTerm(node=AstConst(result if not ast.is_negative_logical else not result))
            else:
                return AstTerm(node=AstConst(False if not ast.is_negative_logical else True))

    if ast.op == AstExprCompareOp.NE:
        # null != null => FALSE
        if __is_null(lhs_node) and __is_null(rhs_node):
            return AstTerm(node=AstConst(False if not ast.is_negative_logical else True))

        # null != value || value != null => FALSE
        if __is_null(lhs_node) and isinstance(rhs_node, AstTerm) and isinstance(rhs_node.node, AstConst) or \
           __is_null(rhs_node) and isinstance(lhs_node, AstTerm) and isinstance(lhs_node.node, AstConst):
            return AstTerm(node=AstConst(True if not ast.is_negative_logical else False))

        # const != const
        if isinstance(lhs_node, AstTerm) and isinstance(lhs_node.node, AstConst) \
                and isinstance(rhs_node, AstTerm) and isinstance(rhs_node.node, AstConst):
            lhs_value = lhs_node.node.get_invariant_value()
            rhs_value = rhs_node.node.get_invariant_value()
            if isinstance(lhs_value, type(rhs_value)):
                result = lhs_value != rhs_value
                return AstTerm(node=AstConst(result if not ast.is_negative_logical else not result))
            else:
                return AstTerm(node=AstConst(True if not ast.is_negative_logical else False))

    return AstExpr(lhs_node, ast.op, rhs_node, ast.is_negative, ast.is_negative_logical, ast.is_escaped)


def __calculate_const_values(ast: AstExpr | AstTerm) -> AstExpr | AstTerm:
    if isinstance(ast, AstExpr):
        if isinstance(ast.op, AstExprCompareOp):
            return __calclulate_const_for_compare_op(ast)
        elif isinstance(ast.op, AstExprConditionOp):
            return __calclulate_const_for_condition_op(ast)
    elif isinstance(ast, AstTerm):
        return __calclulate_const_for_term(ast)

    return ast


def calculate_const_values(ast: AstExpr | AstTerm) -> AstExpr | AstTerm:
    const_ast = __calculate_const_values(ast)
    if isinstance(const_ast, AstExpr) or isinstance(const_ast, AstTerm):
        const_ast.id = ast.id

    bool_value = __try_direct_calculate_ast_term(const_ast)
    if bool_value is not None:
        return AstTerm(node=AstConst(value=bool_value), id=ast.id)

    return const_ast
