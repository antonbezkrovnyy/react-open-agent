from ..ast import *

# check if AstNode depends on variable (AstId)


def check_ast_depends_on_ast_id(ast, ast_ids: list[AstId | str]) -> bool:
    if ast is None:
        return False
    if isinstance(ast, AstId):
        return ast.name in list(map(lambda ast_id: ast_id.name if isinstance(ast_id, AstId) else ast_id, ast_ids))
    if isinstance(ast, AstFunc):
        return any(map(lambda x: check_ast_depends_on_ast_id(x, ast_ids), ast.args))
    if isinstance(ast, AstArray):
        return any(map(lambda x: check_ast_depends_on_ast_id(x, ast_ids), ast.items))
    if isinstance(ast, AstExpr):
        return check_ast_depends_on_ast_id(ast.lhs_node, ast_ids) or check_ast_depends_on_ast_id(ast.rhs_node, ast_ids)
    if isinstance(ast, AstTerm):
        return check_ast_depends_on_ast_id(ast.node, ast_ids)
    return False
