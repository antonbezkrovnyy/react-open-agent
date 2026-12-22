from enum import Enum
from types import NoneType
from typing import Dict, List, Optional, Union
from pydantic.v1 import BaseModel

from .error import *


class AstExprMathOp(Enum):
    PLUS = "+"
    MINUS = "-"
    TIMES = "*"

    @classmethod
    def from_str(cls, op_str: str):
        return cls(op_str)

    def __str__(self):
        return self._value_


class AstExprCompareOp(Enum):
    EQ = "=="
    NE = "!="
    GT = ">"
    GE = ">="
    LT = "<"
    LE = "<="

    @classmethod
    def from_str(cls, op_str: str):
        return cls(op_str)

    def __str__(self):
        return self._value_


class AstExprConditionOp(Enum):
    AND = "and"
    OR = "or"

    @classmethod
    def from_str(cls, op_str: str):
        return cls(op_str)

    def __str__(self):
        return self._value_


class AstUnaryOp(Enum):
    MINUS = "-"
    NOT = "not"


class AstPropsMixin:
    unary_operators: List[AstUnaryOp]
    is_escaped: bool = False

    def __init__(self, is_escaped: bool = False):
        self.is_escaped = is_escaped
        # Application order: innermost operation first, including repeated operators.
        self.unary_operators = []

    def set_escaped(self) -> None:
        self.is_escaped = True


class AstVar:
    id: str
    is_local: bool

    def __init__(self, id: str, is_local: bool = False):
        if isinstance(id, str):
            self.id = id
            self.is_local = is_local
        else:
            raise ConverterException(f"Unknown type: {id} when create {self.__class__.__name__}")


class AstFunc:
    name: str
    args: List[Union["AstExpr", "AstTerm"]]

    def __init__(self, name: str, args: List[Union["AstExpr", "AstTerm"]]):
        if isinstance(name, str):
            self.name = name
        else:
            raise ConverterException(f"Unknown type: {name} when create {self.__class__.__name__}")

        self.args = []
        for arg in args:
            if isinstance(arg, (AstExpr, AstTerm)):
                self.args.append(arg)
            else:
                raise ConverterException(f"Unknown arg type: {args} when create {self.__class__.__name__}")


class AstArr:
    items: List[Union["AstExpr", "AstTerm"]]

    def __init__(self, items: List[Union["AstExpr", "AstTerm"]]):
        self.items = []
        for item in items:
            if isinstance(item, (AstExpr, AstTerm)):
                self.items.append(item)
            else:
                raise ConverterException(f"Unknown item type: {items} when create {self.__class__.__name__}")


class AstConst:
    value: Union[int, bool, str, NoneType, AstArr, AstFunc, AstVar]
    path: List[Union["AstExpr", "AstTerm"]]
    list_illusion: bool

    def __init__(self, value: Union[int, bool, str, NoneType, AstArr, AstFunc, AstVar], list_illusion: bool = False):
        self.path = []
        # Native slash Index reads a string key from the first object of an
        # array in every format. Ordinary bracket Index does not.
        self.list_illusion = list_illusion
        if isinstance(value, (int, bool, str, NoneType, AstArr, AstFunc, AstVar)):
            self.value = value
        else:
            raise ConverterException(f"Unknown type: {value} when create {self.__class__.__name__}")

    def append_path(self, path_item: Union["AstExpr", "AstTerm"]):
        self.path.append(path_item)


class AstSwitchBranch:
    value: Union["AstExpr", "AstTerm"]
    body: Optional["AstBlock"]

    def __init__(
        self,
        value: Union["AstExpr", "AstTerm"],
        body: Optional["AstBlock"]
    ):
        if isinstance(value, (AstExpr, AstTerm)):
            self.value = value
        else:
            raise ConverterException(f"Unknown type: {value} when create {self.__class__.__name__}")

        if body:
            if isinstance(body, AstBlock):
                self.body = body
            else:
                raise ConverterException(f"Unknown branch type: {body} when create {self.__class__.__name__}")


class AstSwitch:
    condition: Union["AstExpr", "AstTerm"]
    branches: Optional[List[AstSwitchBranch]]

    def __init__(
            self,
            condition: Union["AstExpr", "AstTerm"],
            branches: List[AstSwitchBranch],
    ):
        if isinstance(condition, (AstExpr, AstTerm)):
            self.condition = condition
        else:
            raise ConverterException(f"Unknown type: {condition} when create {self.__class__.__name__}")

        self.branches = None
        for branch in branches:
            if isinstance(branch, AstSwitchBranch):
                if self.branches is None:
                    self.branches = [branch]
                else:
                    self.branches.append(branch)
            else:
                raise ConverterException(f"Unknown branch type: {branches} when create {self.__class__.__name__}")


class AstIfBranch:
    body: Optional["AstBlock"]

    def __init__(self, body: "AstBlock"):
        if isinstance(body, AstBlock):
            self.body = body
        else:
            raise ConverterException(f"Unknown type: {body} when create {self.__class__.__name__}")


class AstElifBranch:
    condition: Union["AstExpr", "AstTerm"]
    body: Optional["AstBlock"]

    def __init__(self, condition: Union["AstExpr", "AstTerm"], body: "AstBlock"):
        if isinstance(condition, (AstExpr, AstTerm)):
            self.condition = condition
        else:
            raise ConverterException(f"Unknown type: {condition} when create {self.__class__.__name__}")

        if isinstance(body, AstBlock):
            self.body = body
        else:
            raise ConverterException(f"Unknown type: {body} when create {self.__class__.__name__}")


class AstElseBranch:
    body: Optional["AstBlock"]

    def __init__(self, body: "AstBlock"):
        if isinstance(body, AstBlock):
            self.body = body
        else:
            raise ConverterException(f"Unknown type: {body} when create {self.__class__.__name__}")


class AstIf:
    condition: Union["AstExpr", "AstTerm"]
    body: Optional["AstBlock"]
    elif_branches: Optional[List[AstElifBranch]]
    else_branch: Optional["AstBlock"]

    def __init__(
            self,
            condition: Union["AstExpr", "AstTerm"],
            branches: List[Union[AstIfBranch, AstElifBranch, AstElseBranch]]
    ):
        if isinstance(condition, (AstExpr, AstTerm)):
            self.condition = condition
        else:
            raise ConverterException(f"Unknown type: {condition} when create {self.__class__.__name__}")

        self.body = None
        self.elif_branches = None
        self.else_branch = None
        for branch in branches:
            if isinstance(branch, AstIfBranch):
                self.body = branch.body
            elif isinstance(branch, AstElifBranch):
                if self.elif_branches is None:
                    self.elif_branches = [branch]
                else:
                    self.elif_branches.append(branch)
            elif isinstance(branch, AstElseBranch):
                self.else_branch = branch.body
            else:
                raise ConverterException(f"Unknown branch type: {branches} when create {self.__class__.__name__}")


class AstTerm(AstPropsMixin):
    node: Union[AstConst, AstIf, AstSwitch]

    def __init__(
        self,
        node: Union[AstConst, AstIf, AstSwitch],
        is_escaped: bool = False,
    ) -> None:
        super().__init__(is_escaped=is_escaped)

        if isinstance(node, (AstConst, AstIf, AstSwitch)):
            self.node = node
        else:
            raise ConverterException(f"Unknown type: {node} when create {self.__class__.__name__}")


class AstExpr(AstPropsMixin):
    lhs_node: Union["AstExpr", AstTerm]
    rhs_node: Union["AstExpr", AstTerm]
    op: Union[AstExprCompareOp, AstExprConditionOp, AstExprMathOp]

    def __init__(
            self,
            lhs_node: Union["AstExpr", AstTerm],
            op: Union[AstExprCompareOp, AstExprConditionOp, AstExprMathOp],
            rhs_node: Union["AstExpr", AstTerm],
            is_escaped: bool = False,
    ) -> None:
        super().__init__(is_escaped=is_escaped)

        if isinstance(lhs_node, (AstExpr, AstTerm)):
            self.lhs_node = lhs_node
        else:
            raise ConverterException(f"Unknown type: {lhs_node} when create {self.__class__.__name__}")

        if isinstance(rhs_node, (AstExpr, AstTerm)):
            self.rhs_node = rhs_node
        else:
            raise ConverterException(f"Unknown type: {rhs_node} when create {self.__class__.__name__}")

        if isinstance(op, (AstExprCompareOp, AstExprConditionOp, AstExprMathOp)):
            self.op = op
        else:
            raise ConverterException(f"Unknown type: {op} when create {self.__class__.__name__}")


class AstVarAssign:
    var: str
    is_local: bool

    def __init__(self, var: str, is_local: bool = False):
        self.var = var
        self.is_local = is_local


class AstStatement:
    assign_variable: AstVarAssign
    expr: Union[AstExpr, AstTerm]

    def __init__(self, assign_variable: AstVarAssign, expr: Union[AstExpr, AstTerm]):
        if isinstance(assign_variable, AstVarAssign):
            self.assign_variable = assign_variable
        else:
            raise ConverterException(f"Unknown type: {assign_variable} when create {self.__class__.__name__}")

        if isinstance(expr, (AstExpr, AstTerm)):
            self.expr = expr
        else:
            raise ConverterException(f"Unknown type: {expr} when create {self.__class__.__name__}")


class AstDrop:
    pass


class AstBlock:
    chunks: List[Union[AstStatement, AstExpr, AstTerm, AstDrop]]

    def __init__(self, chunk: Union[AstStatement, AstExpr, AstTerm, AstDrop]):
        if isinstance(chunk, (AstStatement, AstExpr, AstTerm, AstDrop)):
            self.chunks = [chunk]
        else:
            raise ConverterException(f"Unknown type: {chunk} when create {self.__class__.__name__}")

    def merge(self, other: "AstBlock") -> NoneType:
        if not isinstance(other, AstBlock):
            raise ConverterException(f"Unknown type: {other} when merge to {self.__class__.__name__}")

        if self.chunks is None:
            self.chunks = other.chunks
        else:
            self.chunks.extend(other.chunks)

    def append(self, value: Union[AstStatement, AstExpr, AstTerm, AstDrop]) -> NoneType:
        if not isinstance(value, (AstStatement, AstExpr, AstTerm, AstDrop)):
            raise ConverterException(f"Unknown type: {value} when append to {self.__class__.__name__}")
        if self.chunks is None:
            self.chunks = []
        self.chunks.append(value)


class AstGrokKind(Enum):
    TEXT = "TEXT"
    TABULAR = "TABULAR"
    JSON = "JSON"
    EVENTLOG = "EVENTLOG"
    XML = "XML"

    @classmethod
    def from_str(cls, kind_str: str):
        return cls(kind_str)

    def __str__(self):
        return self._value_


class AstGrok:
    kind: AstGrokKind
    pattern: str

    def __init__(self, kind: AstGrokKind, pattern: str):
        if isinstance(kind, AstGrokKind):
            self.kind = kind
        else:
            raise ConverterException(f"Unknown type: {kind} when merge to {self.__class__.__name__}")
        if isinstance(pattern, str):
            self.pattern = pattern
        else:
            raise ConverterException(f"Unknown type: {pattern} when merge to {self.__class__.__name__}")


class AstRule:
    grok: Optional[AstGrok]
    condition: Optional[Union[AstExpr, AstTerm]]
    body: Optional[AstBlock]
    local_variables: Optional[set[str]]

    def __init__(self):
        self.grok = None
        self.condition = None
        self.body = None
        self.local_variables = None

    def merge(self, other: "AstRule") -> NoneType:
        if not isinstance(other, AstRule):
            raise ConverterException(f"Unknown type: {other} when merge to {self.__class__.__name__}")

        if other.grok:
            self.__append_grok(other.grok)
        if other.condition:
            self.__append_condition(other.condition)
        if other.body:
            self.__append_body(other.body)

    def append(self, value: Union[AstGrok, AstExpr, AstTerm, AstBlock]) -> NoneType:
        if isinstance(value, AstGrok):
            self.__append_grok(value)
        elif isinstance(value, (AstExpr, AstTerm)):
            self.__append_condition(value)
        elif isinstance(value, AstBlock):
            self.__append_body(value)
        else:
            raise ConverterException(f"Unknown type value: {value} when append to {self.__class__.__name__}")

    def __append_grok(self, grok: AstGrok) -> NoneType:
        if self.grok is None:
            self.grok = grok

    def __append_condition(self, condition: Union[AstExpr, AstTerm]) -> NoneType:
        if self.condition is None:
            self.condition = condition

    def __append_body(self, body: AstBlock) -> NoneType:
        if self.body is None:
            self.body = body
        else:
            self.body.merge(body)

    def __repr__(self) -> str:
        return str({
            "type": self.__class__.__name__,
            "grok": self.grok,
            "condition": self.condition,
            "body": self.body,
        })


class AstSubformula:
    name: str
    rule: AstRule

    def __init__(self, name: str, rule: AstRule):
        if isinstance(name, str):
            self.name = name
        else:
            raise ConverterException(f"Unknown type: {name} when merge to {self.__class__.__name__}")
        if isinstance(rule, AstRule):
            self.rule = rule
        else:
            raise ConverterException(f"Unknown type: {rule} when merge to {self.__class__.__name__}")


class AstProgram:
    subformulas: Optional[Dict[str, List[AstRule]]]
    rule: Optional[AstRule]

    def __init__(self):
        self.subformulas = None
        self.rule = None

    def append(self, value: Union[AstSubformula, AstRule]) -> NoneType:
        if isinstance(value, AstSubformula):
            self.__append_subformula(value)
        elif isinstance(value, AstRule):
            self.__append_rule(value)
        else:
            raise ConverterException(f"Unknown type value: {value} when append to {self.__class__.__name__}")

    def __append_subformula(self, subformula: AstSubformula) -> NoneType:
        if self.subformulas is None:
            self.subformulas = {}
        if subformula.name not in self.subformulas:
            self.subformulas[subformula.name] = []
        self.subformulas[subformula.name].append(subformula.rule)

    def __append_rule(self, rule: AstRule) -> NoneType:
        if self.rule is None:
            self.rule = rule
        else:
            self.rule.merge(rule)
