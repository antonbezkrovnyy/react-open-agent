from ..ast import *
from ..utils.check_ast_depends_on_ast_id import *


# create AstExpr or AstTerm deep copy
def __build_ast_copy(ast) -> AstExpr | AstTerm | None:
    if isinstance(ast, AstTerm):
        return AstTerm(ast.node, ast.is_negative, ast.is_negative_logical, ast.is_escaped)
    elif isinstance(ast, AstExpr):
        lhs = __build_ast_copy(ast.lhs_node)
        rhs = __build_ast_copy(ast.rhs_node)
        if lhs is None or rhs is None:
            return None
        return AstExpr(lhs, ast.op, rhs, ast.is_negative, ast.is_negative_logical, ast.is_escaped)
    return ast


# replace negative Conditions, such as "not (A or B)", "not (A and B)"
def __replace_negative_operations(ast: AstExpr | AstTerm) -> AstExpr | AstTerm:
    if isinstance(ast, AstExpr) and isinstance(ast.op, AstExprConditionOp):
        result_lhs = __build_ast_copy(ast.lhs_node)
        result_rhs = __build_ast_copy(ast.rhs_node)
        result_op = AstExprConditionOp(ast.op)

        if result_lhs is None or result_rhs is None:
            return ast

        if ast.is_negative_logical:
            result_lhs.set_negative_logical()
            result_rhs.set_negative_logical()
            result_op = AstExprConditionOp.AND if ast.op == AstExprConditionOp.OR else AstExprConditionOp.OR

        # build result expression
        return AstExpr(
            __replace_negative_operations(result_lhs),
            result_op,
            __replace_negative_operations(result_rhs),
            is_negative=False,
            is_negative_logical=False,
            is_escaped=ast.is_escaped or result_op == AstExprConditionOp.OR)

    return ast


# recursive function to build DNF for Ast
def __rebuild_ast_dnf_by_ast_ids(ast: AstExpr | AstTerm, ast_ids: list[AstId | str] | None = None) -> AstExpr | AstTerm:
    # we can normalize to DNF only Logical + NOT negative expressions
    if not isinstance(ast, AstExpr) or not isinstance(ast.op, AstExprConditionOp) or ast.is_negative:
        return ast

    # if the node DOES NOT depend on the variables - we can skip it
    if ast_ids is not None and not check_ast_depends_on_ast_id(ast, ast_ids):
        return ast

    left = __rebuild_ast_dnf_by_ast_ids(ast.lhs_node, ast_ids)
    right = __rebuild_ast_dnf_by_ast_ids(ast.rhs_node, ast_ids)

    if isinstance(ast.op, AstExprConditionOp) and ast.op == AstExprConditionOp.OR:
        return AstExpr(left, AstExprConditionOp.OR, right)
    elif isinstance(ast.op, AstExprConditionOp) and ast.op == AstExprConditionOp.AND:
        if isinstance(left, AstExpr) and left.op == AstExprConditionOp.OR:
            # we should build DNF only for dependant parts
            if ast_ids is None or check_ast_depends_on_ast_id(left, ast_ids):
                # build the DNF for left-side node
                res_left = __rebuild_ast_dnf_by_ast_ids(AstExpr(left.lhs_node, AstExprConditionOp.AND, right), ast_ids)
                res_right = __rebuild_ast_dnf_by_ast_ids(AstExpr(left.rhs_node, AstExprConditionOp.AND, right), ast_ids)
                return AstExpr(res_left, AstExprConditionOp.OR, res_right)
        if isinstance(right, AstExpr) and right.op == AstExprConditionOp.OR:
            # we should build DNF only for dependant parts
            if ast_ids is None or check_ast_depends_on_ast_id(right, ast_ids):
                # build the DNF for right-side node
                res_left = __rebuild_ast_dnf_by_ast_ids(AstExpr(left, AstExprConditionOp.AND, right.lhs_node), ast_ids)
                res_right = __rebuild_ast_dnf_by_ast_ids(AstExpr(left, AstExprConditionOp.AND, right.rhs_node), ast_ids)
                return AstExpr(res_left, AstExprConditionOp.OR, res_right)

        # for other cases we should preserve the original expression
        return AstExpr(left, AstExprConditionOp.AND, right)

    return ast


def rebuild_ast_dnf_by_ast_ids(ast: AstExpr | AstTerm, ast_ids: list[AstId | str] | None = None) -> AstExpr | AstTerm:
    dnf = __rebuild_ast_dnf_by_ast_ids(__replace_negative_operations(ast), ast_ids)
    dnf.id = ast.id
    return dnf
