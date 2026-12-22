from typing import Any, List, Optional
from sly import Parser

from .lexer import MPSiemLexer
from .error import *
from .ast_mapper import *
from .ast import *

# ------------------------------------------------------------------------------
#                               BNF GRAMMAR
# ------------------------------------------------------------------------------
#
# bool_expr:
#   | NOT bool_expr
#   | "(" bool_expr ")"
#   | bool_expr AND bool_expr
#   | bool_expr OR bool_expr
#   | compare_expr
#
# compare_expr:
#   | expr compare_op expr
#   | func
#
# compare_op:
#   | EQ
#   | NE
#   | GT
#   | GE
#   | LE
#   | LT
#
# expr:
#   | "(" expr ")"
#   | expr PLUS expr
#   | expr MINUS expr
#   | expr TIMES expr
#   | MINUS expr
#   | const
#   | func
#
# func:
#   | ID "(" items ")"
#   | ID "(" ")"
#   | ID_FILTER "(" items ")"
#   | ID_FILTER "(" ")"
#   | ID_TABLE "{" bool_expr "}"
#   | ID_TABLE "{" "}"
#
# const:
#   | arr
#   | ID
#   | NULL
#   | BOOLEAN
#   | NUMBER
#   | STRING
#
# arr:
#   | "[" items "]"
#   | "[" "]"
#
# items:
#   | items "," expr
#   | expr
#
# ------------------------------------------------------------------------------


def _is_empty_node(node):
    if node is None:
        return True

    return False


def parse_text_to_ast(text: Optional[str], macros_list: List[Any], variables: dict[str, Any]) -> Any:
    """
    Generate AST node from text expression

    :param text: The text with expression
    :param macros_list: Additional information about existing macroses
    :param variables: Dictionary with the variables, could be used in expression (key->AST node)
    :return: AST Node
    """
    if text is None:
        return None

    # generate lexer to tokenize text expression
    lexer = MPSiemLexer()
    lexems = lexer.tokenize(text)
    if lexems is None:
        return None

    # prepare parser to parse AST node from lexems
    parser = MPSiemParser()
    parser.variables = variables
    parser.macros_list = macros_list

    try:  # parser could throw exception: 'is not boolean expression' if we could not parse the content
        parsed_ast = parser.parse(lexems)
        if parsed_ast is None:
            return None
        return parsed_ast
    except BaseException as e:
        return None


class MPSiemParser(Parser):
    tokens = MPSiemLexer.tokens

    variables: dict[str, Any]
    macros_list: List[Any]

    precedence = (
        ('left', OR),
        ('left', AND),
        ('left', EQ, NE),
        ('left', LT, LE, GE, GT),
        ('left', PLUS, MINUS),
        ('left', TIMES),
        ('left', NOT),
    )

    start = "bool_expr"

    def error(self, p):
        if p:
            raise RuleConverterException(f"Unexpected token \'{p.type}\' at index {p.index}")

        raise RuleConverterException("Is not boolean expression")

    def __build_macros_ast(self, name: str, items: Any) -> Any:
        # find macros by name
        macros = None
        for item in self.macros_list:
            if name == f"filter::{item.name}":
                macros = item
                break

        # check macros is not empty
        if macros is None or macros.formula is None:
            return None

        # prepare macros variables (with arguments or default_values)
        variables: dict[str, Any] = {}
        for param in macros.arguments:
            variable_name = f"${param.name}"
            variable_ast = None
            if param.index < len(items):
                variable_ast = items[param.index]
            elif param.default_value is None:
                variable_ast = AstConst(AstType.NULL)
            else:
                try:
                    variable_ast = parse_text_to_ast(param.default_value, self.macros_list, self.variables)
                except BaseException as e:
                    variable_ast = None

            variables[variable_name] = variable_ast

        # parse macros formula (lexems) with variables
        return parse_text_to_ast(macros.get_formula_content(), self.macros_list, variables)


# ------------------------------------------------------------------------------
# bool_expr:
# ------------------------------------------------------------------------------


    @_('NOT bool_expr')
    def bool_expr(self, p):
        if not _is_empty_node(p.bool_expr):
            p.bool_expr.set_negative()

        return p.bool_expr

    @_('"(" bool_expr ")"')
    def bool_expr(self, p):
        return p.bool_expr

    @_('bool_expr AND bool_expr')
    def bool_expr(self, p):
        if _is_empty_node(p.bool_expr0) or _is_empty_node(p.bool_expr1):
            if _is_empty_node(p.bool_expr0) and _is_empty_node(p.bool_expr1):
                return None
            elif _is_empty_node(p.bool_expr0):
                return p.bool_expr1
            elif _is_empty_node(p.bool_expr1):
                return p.bool_expr0

        return AstBoolExpr(p.bool_expr0, p.bool_expr1, AstLogicalOp.AND)

    @_('bool_expr OR bool_expr')
    def bool_expr(self, p):
        if _is_empty_node(p.bool_expr0) or _is_empty_node(p.bool_expr1):
            if _is_empty_node(p.bool_expr0) and _is_empty_node(p.bool_expr1):
                return None
            elif _is_empty_node(p.bool_expr0):
                return p.bool_expr1
            elif _is_empty_node(p.bool_expr1):
                return p.bool_expr0

        return AstBoolExpr(p.bool_expr0, p.bool_expr1, AstLogicalOp.OR)

    @_('compare_expr')
    def bool_expr(self, p):
        if _is_empty_node(p.compare_expr):
            return None

        return p.compare_expr

# ------------------------------------------------------------------------------
# compare_expr:
# ------------------------------------------------------------------------------

    @_('expr compare_op expr')
    def compare_expr(self, p):
        if _is_empty_node(p.expr0) or _is_empty_node(p.expr1):
            return None

        return AstCompareExpr(p.expr0, p.expr1, p.compare_op)

    @_('func')
    def compare_expr(self, p):
        if _is_empty_node(p.func):
            return None
        return AstCompareExprFunc(p.func)

# ------------------------------------------------------------------------------
# compare_op:
# ------------------------------------------------------------------------------

    @_('EQ', 'NE', 'GT', 'GE', 'LE', 'LT')
    def compare_op(self, p):
        return map_compare_op_to_ast(p[0])

# ------------------------------------------------------------------------------
# expr:
# ------------------------------------------------------------------------------

    @_('"(" expr ")"')
    def expr(self, p):
        return p.expr

    @_('expr PLUS expr')
    def expr(self, p):
        if _is_empty_node(p.expr0) or _is_empty_node(p.expr1):
            if _is_empty_node(p.expr0) and _is_empty_node(p.expr1):
                return None
            elif _is_empty_node(p.expr0):
                return p.expr1
            elif _is_empty_node(p.expr1):
                return p.expr0

        return AstExpr(p.expr0, p.expr1, AstMathOp.PLUS)

    @_('expr MINUS expr')
    def expr(self, p):
        if _is_empty_node(p.expr0) or _is_empty_node(p.expr1):
            if _is_empty_node(p.expr0) and _is_empty_node(p.expr1):
                return None
            elif _is_empty_node(p.expr0):
                return p.expr1
            elif _is_empty_node(p.expr1):
                return p.expr0

        return AstExpr(p.expr0, p.expr1, AstMathOp.MINUS)

    @_('expr TIMES expr')
    def expr(self, p):
        if _is_empty_node(p.expr0) or _is_empty_node(p.expr1):
            if _is_empty_node(p.expr0) and _is_empty_node(p.expr1):
                return None
            elif _is_empty_node(p.expr0):
                return p.expr1
            elif _is_empty_node(p.expr1):
                return p.expr0

        return AstExpr(p.expr0, p.expr1, AstMathOp.TIMES)

    @_('MINUS expr')
    def expr(self, p):
        if not _is_empty_node(p.expr):
            p.expr.set_negative()

        return p.expr

    @_('func')
    def expr(self, p):
        if _is_empty_node(p.func):
            return None
        if isinstance(p.func, (AstExpr, AstExprOperand)):
            return p.func

        return AstExprOperand(p.func)

    @_('const')
    def expr(self, p):
        if _is_empty_node(p.const):
            return None
        return AstExprOperand(p.const)

# ------------------------------------------------------------------------------
# func:
# ------------------------------------------------------------------------------

    @_('ID "(" items ")"')
    def func(self, p):
        for node in p.items:
            if _is_empty_node(node):
                return None

        return map_function_to_ast(p.ID, p.items)

    @_('ID "(" ")"')
    def func(self, p):
        return map_function_to_ast(p.ID, [])

    @_('ID_FILTER "(" items ")"')
    def func(self, p):
        return self.__build_macros_ast(p.ID_FILTER, p.items)

    @_('ID_FILTER "(" ")"')
    def func(self, p):
        return self.__build_macros_ast(p.ID_FILTER, [])

    @_('ID_TABLE "{" bool_expr "}"', 'ID_TABLE "{" "}"')
    def func(self, p):
        return None

# ------------------------------------------------------------------------------
# const:
# ------------------------------------------------------------------------------

    @_('arr')
    def const(self, p):
        filtered_array = list(filter(lambda x: x is not None, p.arr))
        return AstConst(AstType.ARRAY, filtered_array)

    @_('ID')
    def const(self, p):
        if p.ID.startswith("$"):
            return self.variables.get(p.ID)
        return map_id_to_ast(p.ID)

    @_('NULL')
    def const(self, p):
        return AstConst(AstType.NULL)

    @_('BOOLEAN')
    def const(self, p):
        return AstConst(AstType.BOOLEAN, p.BOOLEAN is not None and p.BOOLEAN.lower() == 'true')

    @_('NUMBER')
    def const(self, p):
        return AstConst(AstType.NUMBER, p.NUMBER)

    @_('STRING')
    def const(self, p):
        return AstConst(AstType.STRING, p.STRING)


# ------------------------------------------------------------------------------
# arr:
# ------------------------------------------------------------------------------

    @_('"[" items "]"')
    def arr(self, p):
        return p.items

    @_('"[" "]"')
    def arr(self, p):
        return []

# ------------------------------------------------------------------------------
# items:
# ------------------------------------------------------------------------------

    @_('items "," expr')
    def items(self, p):
        p.items.append(p.expr)
        return p.items

    @_('expr')
    def items(self, p):
        return [p.expr]
