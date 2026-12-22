from typing import Dict, List
from sly import Parser as SLYParser

from .optimizer import replace_ast_id_with_values

from .lexer import Lexer
from .filter_function import *
from .error import *
from .ast import *

# ------------------------------------------------------------------------------
#                               BNF GRAMMAR
# ------------------------------------------------------------------------------
#
# expr:
#   | "(" expr ")"
#   | expr OR expr
#   | expr AND expr
#   | expr EQ expr
#   | expr NE expr
#   | expr GE expr
#   | expr LE expr
#   | expr GT expr
#   | expr LT expr
#   | expr PLUS expr
#   | expr MINUS expr
#   | expr TIMES expr
#   | MINUS expr
#   | PLUS expr
#   | NOT expr
#   | term
#   | ID_FILTER "(" items ")"
#   | ID_FILTER "(" ")"
#
# term:
#   | array
#   | ID_COLUMN
#   | ID
#   | const
#   | func
#   | term "[" expr "]"
#
# const:
#   | NULL
#   | BOOLEAN
#   | NUMBER
#   | STRING
#
# func:
#   | ID "(" items ")"
#   | ID "(" ")"
#   | ID_TABLE "{" expr "}"
#   | ID_TABLE "{" "}"
#
# array:
#   | "[" items "]"
#   | "[" "]"
#
# items:
#   | items "," expr
#   | expr


class Parser(SLYParser):
    tokens = Lexer.tokens

    start = "expr"

    precedence = (
        ('left', OR),
        ('left', AND),
        ('left', EQ, NE),
        ('left', LT, LE, GE, GT),
        ('left', PLUS, MINUS),
        ('left', TIMES),
        ('left', NOT),
        ('right', UMINUS),
    )

    def __init__(self,
                 filter_functions: Dict[str, FilterFunction] = {},
                 filter_function_callstack: List[str] = [],
                 table_names: List[str] = [],
                 queries: List[AstQuery] = []):
        super().__init__()
        self.filter_functions = filter_functions  # Used for inline to ast MPSIEM filter functions
        self.filter_function_callstack = filter_function_callstack  # Used for detect recursive filter functions call
        self.table_names = table_names  # Used for inline to ast MPSIEM table functions
        self.queries = queries

    def error(self, token):
        '''
        Override error handling function.
        '''
        if token:
            lineno = getattr(token, 'lineno', 0)
            if lineno:
                raise SyntaxError(f"sly: Syntax error at line {lineno}, token={token.type}")
            else:
                raise SyntaxError(f'sly: Syntax error, token={token.type}')
        else:
            raise SyntaxError('sly: Parse error in input. EOF')

    def __detect__recursive_callback_loop(self, filter_function: FilterFunction) -> None:
        if filter_function.name in self.filter_function_callstack:
            raise ParserException(
                f"Detect recursive function call: {filter_function.name} (callstack: {self.filter_function_callstack})"
            )

    def __call_filter_function(self, filter_function: FilterFunction) -> AstExpr | AstTerm | NoneType:
        lexer = Lexer()
        parser = self.__class__(
            filter_functions=self.filter_functions,
            filter_function_callstack=[*self.filter_function_callstack, filter_function.name],
            table_names=self.table_names,
            queries=self.queries
        )
        return parser.parse(lexer.tokenize(filter_function.body))

    def __build_replace_values(self, call_args: List[AstExpr | AstTerm], filter_function_args: List[FilterFunctionArg]):
        values: Dict[str, Any] = {}

        for index, filter_function_arg in enumerate(filter_function_args):
            value_name = f"${filter_function_arg.name}"
            value = AstTerm(node=AstConst(filter_function_arg.default_value))
            if index < len(call_args):
                value = call_args[index]

            values[value_name] = value

        return values

    def __inline_filter_func(self, name: str, args: List[AstExpr | AstTerm]) -> AstExpr | AstTerm | NoneType:
        filter_function = self.filter_functions.get(name)
        if filter_function is None:
            return None
        else:
            self.__detect__recursive_callback_loop(filter_function)

        ast = self.__call_filter_function(filter_function)
        values = self.__build_replace_values(call_args=args, filter_function_args=filter_function.args)
        replaced_ast = replace_ast_id_with_values(ast=ast, values=values)
        if isinstance(replaced_ast, (AstExpr, AstTerm)):
            replaced_ast.set_escaped()
        return replaced_ast

    def __inline_exec_query(self, function_args):
        if len(function_args) == 2 and isinstance(function_args[0], AstTerm) and isinstance(function_args[1], AstTerm) \
                and isinstance(function_args[0].node, AstConst) and isinstance(function_args[0].node.value, str) \
                and isinstance(function_args[1].node, AstArray):
            exec_query_args = function_args[1].node.items
            exec_query = next((q for q in self.queries if q.name == function_args[0].node.get_value()), None)
            if exec_query is not None and len(exec_query_args) == len(exec_query.args) \
                    and any(exec_query.table == table_name for table_name in self.table_names):
                values: Dict[str, AstExpr | AstTerm] = {}
                for index, arg in enumerate(exec_query.args):
                    values[arg.name] = exec_query_args[index]
                expr = replace_ast_id_with_values(exec_query.expr, values)
                if expr is not None:
                    return AstTableFunc(exec_query.table, expr)
        return None

# ------------------------------------------------------------------------------
# expr:
# ------------------------------------------------------------------------------

    @_('"(" expr ")"')
    def expr(self, p):
        if p.expr is None:
            return None
        elif isinstance(p.expr, (AstExpr, AstTerm)):
            p.expr.set_escaped()
            return p.expr
        elif isinstance(p.expr, AstFunc):
            return AstTerm(p.expr, is_escaped=True)

        raise ParserException(f"Unexpected node: {p.expr}")

    @_('expr OR expr')
    def expr(self, p):
        if p.expr0 is None or p.expr1 is None:
            return None

        return AstExpr(lhs_node=p.expr0, op=AstExprConditionOp.OR, rhs_node=p.expr1)

    @_('expr AND expr')
    def expr(self, p):
        if p.expr0 is None:
            return p.expr1
        elif p.expr1 is None:
            return p.expr0

        return AstExpr(lhs_node=p.expr0, op=AstExprConditionOp.AND, rhs_node=p.expr1)

    @_('expr EQ expr', 'expr NE expr', 'expr GE expr', 'expr LE expr', 'expr GT expr', 'expr LT expr')
    def expr(self, p):
        if p.expr0 is None or p.expr1 is None:
            return None

        op = AstExprCompareOp.from_str(p[1])
        return AstExpr(lhs_node=p.expr0, op=op, rhs_node=p.expr1)

    @_('expr PLUS expr')
    def expr(self, p):
        if p.expr0 is None or p.expr1 is None:
            return None

        return AstFunc(name="add", args=[p.expr0, p.expr1])

    @_('expr MINUS expr')
    def expr(self, p):
        if p.expr0 is None or p.expr1 is None:
            return None

        return AstFunc(name="sub", args=[p.expr0, p.expr1])

    @_('expr TIMES expr')
    def expr(self, p):
        if p.expr0 is None or p.expr1 is None:
            return None

        return AstFunc(name="mul", args=[p.expr0, p.expr1])

    @_('MINUS expr %prec UMINUS')
    def expr(self, p):
        if p.expr is None:
            return None
        elif isinstance(p.expr, (AstExpr, AstTerm)):
            p.expr.set_negative()
            return p.expr

        raise ParserException(f"Unexpected node: {p.expr}")

    @_('PLUS expr')
    def expr(self, p):
        return p.expr

    @_('NOT expr')
    def expr(self, p):
        if p.expr is None:
            return None
        elif isinstance(p.expr, (AstExpr, AstTerm)):
            p.expr.set_negative_logical()
            return p.expr

        raise ParserException(f"Unexpected node: {p.expr}")

    @_('term')
    def expr(self, p):
        return p.term

    @_('ID_FILTER "(" items ")"')
    def expr(self, p):
        if None in p.items:
            return None

        return self.__inline_filter_func(p.ID_FILTER, p.items)

    @_('ID_FILTER "(" ")"')
    def expr(self, p):
        return self.__inline_filter_func(p.ID_FILTER, [])

# ------------------------------------------------------------------------------
# term:
# ------------------------------------------------------------------------------
    @_('array')
    def term(self, p):
        if p.array is None:
            return None

        return AstTerm(node=p.array)

    @_('ID_COLUMN')
    def term(self, p):
        return AstTerm(node=AstTableColumn(name=p.ID_COLUMN[8:]))

    @_('ID')
    def term(self, p):
        return AstTerm(node=AstId(name=p.ID))

    @_('const')
    def term(self, p):
        return AstTerm(node=p.const)

    @_('func')
    def term(self, p):
        if p.func is None:
            return None

        return AstTerm(node=p.func)

    @_('term "[" expr "]"')
    def term(self, p):
        return None

# ------------------------------------------------------------------------------
# const:
# ------------------------------------------------------------------------------

    @_('NULL')
    def const(self, p):
        return AstConst(value=None)

    @_('BOOLEAN')
    def const(self, p):
        return AstConst(value=True if p.BOOLEAN.lower() == "true" else False)

    @_('NUMBER')
    def const(self, p):
        return AstConst(value=int(p.NUMBER))

    @_('STRING')
    def const(self, p):
        return AstConst(value=p.STRING)


# ------------------------------------------------------------------------------
# func:
# ------------------------------------------------------------------------------

    @_('ID "(" items ")"')
    def func(self, p):
        if None in p.items:
            return None

        try:
            # replace exec_query with table_search
            if p.ID == "exec_query":
                return self.__inline_exec_query(p.items)

            return AstFunc(name=p.ID, args=p.items)
        except AstNotFoundException:
            # print(f"Not implemented function: {p.ID}")
            return None

    @_('ID "(" ")"')
    def func(self, p):
        try:
            return AstFunc(name=p.ID, args=[])
        except AstNotFoundException:
            # print(f"Not implemented function: {p.ID}")
            return None

    @_('ID_TABLE "{" expr "}"')
    def func(self, p):
        if p.expr is None:
            return None
        if any(p.ID_TABLE == f"table::{table_name}" for table_name in self.table_names):
            return AstTableFunc(table_name=p.ID_TABLE[7:], expr=p.expr)
        return None

    @_('ID_TABLE "{" "}"')
    def func(self, p):
        return None

# ------------------------------------------------------------------------------
# array:
# ------------------------------------------------------------------------------
    @_('"[" items "]"')
    def array(self, p):
        if None in p.items:
            return None
        return AstArray(items=p.items)

    @_('"[" "]"')
    def array(self, p):
        return AstArray(items=[])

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
