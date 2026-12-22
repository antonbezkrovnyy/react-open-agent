
from typing import Any, Dict

from ..ast import *


def replace_ast_id_with_column(ast) -> Any:
    if isinstance(ast, AstExpr):
        return AstExpr(
            lhs_node=replace_ast_id_with_column(ast.lhs_node),
            op=ast.op,
            rhs_node=replace_ast_id_with_column(ast.rhs_node),
            is_negative=ast.is_negative,
            is_negative_logical=ast.is_negative_logical,
            is_escaped=ast.is_escaped,
            id=ast.id
        )
    elif isinstance(ast, AstTerm):
        return AstTerm(
            node=replace_ast_id_with_column(ast.node),
            is_negative=ast.is_negative,
            is_negative_logical=ast.is_negative_logical,
            is_escaped=ast.is_escaped,
            id=ast.id
        )
    elif isinstance(ast, AstTableColumn):
        return ast
    elif isinstance(ast, AstId):
        if ast.name.startswith("$"):
            return ast
        return AstTableColumn(ast.name)
    elif isinstance(ast, AstTableFunc):
        return AstTableFunc(ast.table_name, replace_ast_id_with_column(ast.args[0]))
    elif isinstance(ast, AstFunc):
        return AstFunc(
            name=ast.name,
            args=list(map(lambda arg: replace_ast_id_with_column(arg), ast.args))
        )
    elif isinstance(ast, AstArray):
        return AstArray(
            items=list(map(lambda arg: replace_ast_id_with_column(arg), ast.items))
        )

    return ast
