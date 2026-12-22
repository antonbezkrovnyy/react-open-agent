# -----------------------------------------------------------------------------
# calc.py
# -----------------------------------------------------------------------------
from sly import Parser as SLYParser


from .lexer import Lexer, parse_slash_index
from .ast import *
from .error import *

# ------------------------------------------------------------------------------
#                               BNF GRAMMAR
# ------------------------------------------------------------------------------
#
# program:
#   | program program_chunk
#   | program_chunk
#
# program_chunk:
#   | SUBFORMULA STRING rule ENDSUBFORMULA
#   | rule
#
# rule:
#   | rule rule_chunk
#   | rule_chunk
#
# rule_chunk:
#   | grok_kind ASSIGN STRING
#   | COND ASSIGN expr
#   | block
#
# grok_kind:
#   | TEXT
#   | TABULAR
#   | JSON
#   | EVENTLOG
#   | XML
#
# block:
#   | block block_chunk
#   | block_chunk
#
# block_chunk:
#   | var_assign ASSIGN expr
#   | expr
#   | DROP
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
#
# term:
#   | const
#   | IF expr if_body ENDIF
#   | IF expr ENDIF
#   | SWITCH expr switch_body ENDSWITCH
#
# if_body:
#   | if_body ELIF expr THEN block
#   | if_body ELIF expr THEN
#   | if_body ELSE block
#   | if_body ELSE
#   | THEN block
#   | THEN
#
# switch_body:
#   | switch_body CASE expr block
#   | switch_body CASE expr
#   | CASE expr block
#   | CASE expr
#
# const:
#   | indexable
#   | slash_access
#   | slash_access "["  (syntax error unless followed by NUMBER "]")
#   | literal
#   | literal "["  (syntax error, not a following array statement)
#
# literal:
#   | arr
#   | NULL
#   | BOOLEAN
#   | NUMBER
#   | STRING
#
# indexable:
#   | ROOT "[" STRING "]"
#   | indexable "[" expr "]"
#   | var
#   | func
#
# slash_access:
#   | var SLASH_SEGMENT
#   | slash_access SLASH_SEGMENT
#   | slash_access "[" NUMBER "]"
#
# var_assign:
#   | ID
#
# var:
#   | ID
#
# func:
#   | ID "(" items ")"
#   | ID "(" ")"
#
# arr:
#   | "[" items "]"
#   | "[" "]"
#
# items:
#   | items "," expr
#   | expr


class Parser(SLYParser):
    tokens = Lexer.tokens

    precedence = (
        ("left", OR),  # type: ignore
        ("left", AND),  # type: ignore
        ("left", EQ, NE),  # type: ignore
        ("left", LT, LE, GE, GT),  # type: ignore
        ("left", PLUS, MINUS),  # type: ignore
        ("left", TIMES),  # type: ignore
        ("left", NOT),  # type: ignore
        ("right", UMINUS),  # type: ignore
    )

    def error(self, p):
        if p:
            raise ConverterException(f"Unexpected token \'{p.type}\' at index {p.index} (tokens: {list(self.tokens)})")

        raise ConverterException("Is not a rule")

# ------------------------------------------------------------------------------
# program:
# ------------------------------------------------------------------------------
    @_('program program_chunk')  # type: ignore
    def program(self, p) -> AstProgram:
        _program: AstProgram = p.program
        _program.append(p.program_chunk)

        return _program

    @_('program_chunk')  # type: ignore
    def program(self, p) -> AstProgram:
        _program: AstProgram = AstProgram()  # type: ignore
        _program.append(p.program_chunk)

        return _program

# ------------------------------------------------------------------------------
# program_chunk:
# ------------------------------------------------------------------------------
    @_('SUBFORMULA STRING rule ENDSUBFORMULA')  # type: ignore
    def program_chunk(self, p) -> AstSubformula:
        _subformula: AstSubformula = AstSubformula(name=p.STRING, rule=p.rule)

        return _subformula

    @_('rule')  # type: ignore
    def program_chunk(self, p) -> AstRule:
        return p.rule

# ------------------------------------------------------------------------------
# rule:
# ------------------------------------------------------------------------------
    @_('rule rule_chunk')  # type: ignore
    def rule(self, p) -> AstRule:
        _rule: AstRule = p.rule
        _rule.append(p.rule_chunk)

        return _rule

    @_('rule_chunk')  # type: ignore
    def rule(self, p) -> AstRule:
        _rule: AstRule = AstRule()  # type: ignore
        _rule.append(p.rule_chunk)

        return _rule

# ------------------------------------------------------------------------------
# rule_chunk:
# ------------------------------------------------------------------------------
    @_('grok_kind ASSIGN STRING')  # type: ignore
    def rule_chunk(self, p):
        _grok = AstGrok(kind=p.grok_kind, pattern=p.STRING)

        return _grok

    @_('COND ASSIGN expr')  # type: ignore
    def rule_chunk(self, p) -> Union[AstExpr, AstTerm]:
        return p.expr

    @_('block')  # type: ignore
    def rule_chunk(self, p) -> AstBlock:
        return p.block

# ------------------------------------------------------------------------------
# grok_kind:
# ------------------------------------------------------------------------------
    @_('TEXT', 'TABULAR', 'JSON', 'EVENTLOG', 'XML')  # type: ignore
    def grok_kind(self, p) -> AstGrokKind:
        return AstGrokKind.from_str(p[0])

# ------------------------------------------------------------------------------
# block:
# ------------------------------------------------------------------------------
    @_('block block_chunk')  # type: ignore
    def block(self, p) -> AstBlock:
        _block: AstBlock = p.block
        _block.append(p.block_chunk)

        return _block

    @_('block_chunk')  # type: ignore
    def block(self, p) -> AstBlock:
        return AstBlock(chunk=p.block_chunk)

# ------------------------------------------------------------------------------
# block_chunk:
# ------------------------------------------------------------------------------
    @_('var_assign ASSIGN expr')  # type: ignore
    def block_chunk(self, p) -> AstStatement:
        return AstStatement(assign_variable=p.var_assign, expr=p.expr)

    @_('expr')  # type: ignore
    def block_chunk(self, p):
        return p.expr

    @_('DROP')  # type: ignore
    def block_chunk(self, _) -> AstDrop:
        return AstDrop()
# ------------------------------------------------------------------------------
# expr:
# ------------------------------------------------------------------------------

    @_('"(" expr ")"')  # type: ignore
    def expr(self, p) -> Union[AstExpr, AstTerm]:
        _expr: Union[AstExpr, AstTerm] = p.expr
        _expr.set_escaped()

        return _expr

    @_('"(" expr ")" "["')  # type: ignore
    def expr(self, p):
        # Without this error production, XP's separator-free block grammar
        # would silently accept (expr)[0] as two independent expressions.
        self.error(p._slice[-1])

    @_('expr OR expr')  # type: ignore
    def expr(self, p) -> AstExpr:
        return AstExpr(lhs_node=p.expr0, op=AstExprConditionOp.OR, rhs_node=p.expr1)

    @_('expr AND expr')  # type: ignore
    def expr(self, p):
        return AstExpr(lhs_node=p.expr0, op=AstExprConditionOp.AND, rhs_node=p.expr1)

    @_('expr EQ expr', 'expr NE expr', 'expr GE expr', 'expr LE expr', 'expr GT expr', 'expr LT expr')  # type: ignore
    def expr(self, p):
        op: AstExprCompareOp = AstExprCompareOp.from_str(p[1])
        return AstExpr(lhs_node=p.expr0, op=op, rhs_node=p.expr1)

    @_('expr PLUS expr')  # type: ignore
    def expr(self, p):
        return AstExpr(lhs_node=p.expr0, op=AstExprMathOp.PLUS, rhs_node=p.expr1)

    @_('expr MINUS expr')  # type: ignore
    def expr(self, p):
        return AstExpr(lhs_node=p.expr0, op=AstExprMathOp.MINUS, rhs_node=p.expr1)

    @_('expr TIMES expr')  # type: ignore
    def expr(self, p):
        return AstExpr(lhs_node=p.expr0, op=AstExprMathOp.TIMES, rhs_node=p.expr1)

    @_('MINUS expr %prec UMINUS')  # type: ignore
    def expr(self, p) -> Union[AstExpr, AstTerm]:
        _expr: Union[AstExpr, AstTerm] = p.expr
        _expr.unary_operators.append(AstUnaryOp.MINUS)

        return _expr

    @_('PLUS expr')  # type: ignore
    def expr(self, p):
        return p.expr

    @_('NOT expr')  # type: ignore
    def expr(self, p) -> Union[AstExpr, AstTerm]:
        _expr: Union[AstExpr, AstTerm] = p.expr
        _expr.unary_operators.append(AstUnaryOp.NOT)

        return _expr

    @_('term')  # type: ignore
    def expr(self, p) -> AstTerm:
        return p.term

# ------------------------------------------------------------------------------
# term:
# ------------------------------------------------------------------------------
    @_('const')  # type: ignore
    def term(self, p) -> AstTerm:
        return AstTerm(node=p[0])

    @_('IF expr if_body ENDIF')  # type: ignore
    def term(self, p) -> AstTerm:
        _node = AstIf(condition=p.expr, branches=p.if_body)
        return AstTerm(node=_node)

    @_('IF expr ENDIF')  # type: ignore
    def term(self, p) -> AstTerm:
        _node = AstIf(condition=p.expr, branches=[])
        return AstTerm(node=_node)

    @_('SWITCH expr switch_body ENDSWITCH')  # type: ignore
    def term(self, p) -> AstTerm:
        _switch: AstSwitch = AstSwitch(condition=p.expr, branches=p.switch_body)

        return AstTerm(node=_switch)

# ------------------------------------------------------------------------------
# if_body:
# ------------------------------------------------------------------------------
    @_('if_body ELIF expr THEN block')  # type: ignore
    def if_body(self, p) -> List[Union[AstIfBranch, AstElifBranch, AstElseBranch]]:
        _branches: List[Union[AstIfBranch, AstElifBranch, AstElseBranch]] = p.if_body
        _branches.append(AstElifBranch(condition=p.expr, body=p.block))

        return _branches

    @_('if_body ELIF expr THEN')  # type: ignore
    def if_body(self, p) -> List[Union[AstIfBranch, AstElifBranch, AstElseBranch]]:
        return p.if_body

    @_('if_body ELSE block')  # type: ignore
    def if_body(self, p) -> List[Union[AstIfBranch, AstElifBranch, AstElseBranch]]:
        _branches: List[Union[AstIfBranch, AstElifBranch, AstElseBranch]] = p.if_body
        _branches.append(AstElseBranch(body=p.block))

        return _branches

    @_('if_body ELSE')  # type: ignore
    def if_body(self, p) -> List[Union[AstIfBranch, AstElifBranch, AstElseBranch]]:
        return p.if_body

    @_('THEN block')  # type: ignore
    def if_body(self, p) -> List[AstIfBranch]:
        return [AstIfBranch(body=p.block)]

    @_('THEN')  # type: ignore
    def if_body(self, p) -> List[AstIfBranch]:
        return []

# ------------------------------------------------------------------------------
# switch_body:
# ------------------------------------------------------------------------------
    @_('switch_body CASE expr block')  # type: ignore
    def switch_body(self, p) -> List[AstSwitchBranch]:
        _switch_body: List[AstSwitchBranch] = p.switch_body
        _switch_body.append(AstSwitchBranch(value=p.expr, body=p.block))

        return _switch_body

    @_('switch_body CASE expr')  # type: ignore
    def switch_body(self, p) -> List[AstSwitchBranch]:
        _switch_body: List[AstSwitchBranch] = p.switch_body
        _switch_body.append(AstSwitchBranch(value=p.expr, body=None))

        return _switch_body

    @_('CASE expr block')  # type: ignore
    def switch_body(self, p) -> List[AstSwitchBranch]:
        return [AstSwitchBranch(value=p.expr, body=p.block)]

    @_('CASE expr')  # type: ignore
    def switch_body(self, p) -> List[AstSwitchBranch]:
        return [AstSwitchBranch(value=p.expr, body=None)]

# ------------------------------------------------------------------------------
# const:
# ------------------------------------------------------------------------------
    @_('ROOT "[" STRING "]"')  # type: ignore
    def indexable(self, p) -> AstConst:
        root = AstConst(value=AstVar(id="$"))
        root.append_path(AstTerm(AstConst(p.STRING)))
        return root

    @_('indexable "[" expr "]"')  # type: ignore
    def indexable(self, p) -> AstConst:
        _const: AstConst = p.indexable
        _const.append_path(p.expr)

        return _const

    @_('arr')  # type: ignore
    def literal(self, p) -> AstConst:
        return AstConst(value=p[0])

    @_('var')  # type: ignore
    def indexable(self, p) -> AstConst:
        return AstConst(value=p[0])

    @_('func')  # type: ignore
    def indexable(self, p) -> AstConst:
        return AstConst(value=p[0])

    @_('indexable')  # type: ignore
    def const(self, p) -> AstConst:
        return p.indexable

    @_('var SLASH_SEGMENT')  # type: ignore
    def slash_access(self, p) -> AstConst:
        # A slash path starts at a named variable/field, never at a function,
        # root bracket, ordinary Index, literal or parenthesized expression.
        value = AstConst(p.var, list_illusion=True)
        value.append_path(AstTerm(AstConst(p.SLASH_SEGMENT)))
        return value

    @_('slash_access SLASH_SEGMENT')  # type: ignore
    def slash_access(self, p) -> AstConst:
        value: AstConst = p.slash_access
        value.append_path(AstTerm(AstConst(p.SLASH_SEGMENT)))
        return value

    @_('slash_access "[" NUMBER "]"')  # type: ignore
    def slash_access(self, p) -> AstConst:
        # Native slash grammar permits only unsigned literal numeric suffixes,
        # including repeated [n]. Ordinary [expr] remains a separate grammar.
        value: AstConst = p.slash_access
        value.append_path(AstTerm(AstConst(parse_slash_index(p.NUMBER))))
        return value

    @_('slash_access')  # type: ignore
    def const(self, p) -> AstConst:
        return p.slash_access

    @_('slash_access "["')  # type: ignore
    def const(self, p):
        # Otherwise /item["leaf"] could silently become a slash expression
        # followed by an independent array statement in a separator-free block.
        self.error(p._slice[-1])

    @_('literal')  # type: ignore
    def const(self, p) -> AstConst:
        return p.literal

    @_('literal "["')  # type: ignore
    def const(self, p):
        # Prefer a syntax error to interpreting literal[expr] as a new array.
        self.error(p._slice[-1])

    @_('NULL')  # type: ignore
    def literal(self, p) -> AstConst:
        return AstConst(value=p[0])

    @_('BOOLEAN')  # type: ignore
    def literal(self, p) -> AstConst:
        return AstConst(value=p[0])

    @_('NUMBER')  # type: ignore
    def literal(self, p) -> AstConst:
        return AstConst(value=int(p.NUMBER.lstrip('0') or '0'))

    @_('STRING')  # type: ignore
    def literal(self, p) -> AstConst:
        return AstConst(value=p[0])

# ------------------------------------------------------------------------------
# var_assign:
# ------------------------------------------------------------------------------
    @_('ID')  # type: ignore
    def var_assign(self, p) -> AstVarAssign:
        return AstVarAssign(var=p[0])

# ------------------------------------------------------------------------------
# var:
# ------------------------------------------------------------------------------
    @_('ID')  # type: ignore
    def var(self, p) -> AstVar:
        return AstVar(id=p[0])

# ------------------------------------------------------------------------------
# func:
# ------------------------------------------------------------------------------
    @_('ID "(" items ")"')  # type: ignore
    def func(self, p) -> AstFunc:
        return AstFunc(name=p.ID, args=p.items)

    @_('ID "(" ")"')  # type: ignore
    def func(self, p) -> AstFunc:
        return AstFunc(name=p.ID, args=[])

# ------------------------------------------------------------------------------
# arr:
# ------------------------------------------------------------------------------
    @_('"[" items "]"')  # type: ignore
    def arr(self, p) -> AstArr:
        return AstArr(items=p.items)

    @_('"[" "]"')  # type: ignore
    def arr(self, p) -> AstArr:
        return AstArr(items=[])

# ------------------------------------------------------------------------------
# items:
# ------------------------------------------------------------------------------
    @_('items "," expr')  # type: ignore
    def items(self, p) -> List[Union["AstExpr", "AstTerm"]]:
        _items: List[Union["AstExpr", "AstTerm"]] = p.items
        _items.append(p.expr)
        return _items

    @_('expr')  # type: ignore
    def items(self, p) -> List[Union["AstExpr", "AstTerm"]]:
        return [p.expr]
