from ..ast import *


def __build_in_list_or_expression(ast_id: AstId, items: list[AstExpr | AstTerm]) -> AstExpr:
    if len(items) == 1:
        return AstExpr(
            lhs_node=AstTerm(node=ast_id),
            op=AstExprCompareOp.EQ,
            rhs_node=items[0]
        )
    return AstExpr(
        lhs_node=__build_in_list_or_expression(ast_id, items[0:1]),
        op=AstExprConditionOp.OR,
        rhs_node=__build_in_list_or_expression(ast_id, items[1:]),
    )


def replace_function_in_list(ast: AstExpr | AstTerm, ast_id: AstId | str | None = None) -> AstExpr | AstTerm:
    if isinstance(ast, AstExpr):
        lhs = replace_function_in_list(ast.lhs_node, ast_id)
        rhs = replace_function_in_list(ast.rhs_node, ast_id)
        return AstExpr(lhs, ast.op, rhs, ast.is_negative, ast.is_negative_logical, ast.is_escaped, ast.id)
    elif isinstance(ast, AstTerm) and isinstance(ast.node, AstFunc) and ast.node.name == "in_list":
        # it should be only 2 arguments
        if len(ast.node.args) != 2:
            return ast
        # [0] => it should be array
        if not isinstance(ast.node.args[0], AstTerm) or not isinstance(ast.node.args[0].node, AstArray):
            return ast
        # [0] => it should be array of constants
        if not all(isinstance(i, AstTerm) and isinstance(i.node, AstConst) for i in ast.node.args[0].node.items):
            return ast
        # [1] => it should be ast_id variable
        if not isinstance(ast.node.args[1], AstTerm) or not isinstance(ast.node.args[1].node, AstId):
            return ast
        # [1] => it should be searchable variable
        if ast_id is None or ast.node.args[1].node.name == (ast_id.name if isinstance(ast_id, AstId) else ast_id):
            replacement = __build_in_list_or_expression(ast.node.args[1].node, ast.node.args[0].node.items)
            replacement.is_escaped = True
            replacement.is_negative_logical = ast.is_negative_logical
            replacement.id = ast.id
            return replacement

    return ast
