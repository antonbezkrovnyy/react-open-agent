
from typing import Any, Dict

from ..ast import *


def replace_ast_id_with_values(ast, values: Dict[str, Any]) -> Any:
    if isinstance(ast, AstExpr):
        return AstExpr(
            lhs_node=replace_ast_id_with_values(ast.lhs_node, values=values),
            op=ast.op,
            rhs_node=replace_ast_id_with_values(ast.rhs_node, values=values),
            is_negative=ast.is_negative,
            is_negative_logical=ast.is_negative_logical,
            is_escaped=ast.is_escaped,
            id=ast.id
        )
    elif isinstance(ast, AstTerm):
        return AstTerm(
            node=replace_ast_id_with_values(ast.node, values=values),
            is_negative=ast.is_negative,
            is_negative_logical=ast.is_negative_logical,
            is_escaped=ast.is_escaped,
            id=ast.id
        )
    elif isinstance(ast, AstTableColumn):
        return ast
    elif isinstance(ast, AstId):
        value = values.get(ast.name)
        if value is None:
            return ast
        else:
            return value
    elif isinstance(ast, AstTableFunc):
        return AstTableFunc(ast.table_name, replace_ast_id_with_values(ast.args[0], values=values))
    elif isinstance(ast, AstFunc):
        return AstFunc(
            name=ast.name,
            args=list(map(lambda arg: replace_ast_id_with_values(arg, values=values), ast.args))
        )
    elif isinstance(ast, AstArray):
        return AstArray(
            items=list(map(lambda arg: replace_ast_id_with_values(arg, values=values), ast.items))
        )

    return ast
