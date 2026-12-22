from typing import Dict

from .ast import AstExpr
from .error import *
from .filter_function import *
from .lexer import Lexer
from .parser import Parser
from .optimizer import *
from .rule_groups import *
from .translate_to_ruby import *
from .translate_to_vrl import *
from .build_nested_rule_groups import *

DEFAULT_AST_ID_NAME = "event_src.title"
DEFAULT_DEEP_COUNT = 20


def build_rules_tree(ast_list: List[AstExpr | AstTerm], ast_id_name: str = DEFAULT_AST_ID_NAME, deep_count: int = DEFAULT_DEEP_COUNT) -> RuleGroups:
    rule_groups = rule_groups_from_ast_list(ast_id=AstId(name=ast_id_name), ast_list=ast_list)
    rule_groups.optimize()
    rule_groups = build_nested_rule_groups(rule_groups, deep_count=deep_count)
    rule_groups.optimize()

    return rule_groups


def parse_correlation_rule_to_ast(
    rule: str,
    filter_functions: Dict[str, FilterFunction] = {},
    table_names: List[str] = [],
    correlation_rule_queries: List[AstQuery] = [],
    is_calculate_const_values: bool = True,
    is_replace_correlation_name_id: bool = True,
    id: str | None = None
) -> AstExpr | AstTerm | NoneType:
    lexer = Lexer()
    parser = Parser(filter_functions=filter_functions, table_names=table_names, queries=correlation_rule_queries)
    ast = parser.parse(lexer.tokenize(rule))
    if ast is None:
        return None
    if is_replace_correlation_name_id:
        ast = replace_ast_id_with_values(ast=ast, values={"correlation_name": AstConst(value=None)})
    if is_calculate_const_values:
        ast = calculate_const_values(ast)
    ast.id = id
    return ast
