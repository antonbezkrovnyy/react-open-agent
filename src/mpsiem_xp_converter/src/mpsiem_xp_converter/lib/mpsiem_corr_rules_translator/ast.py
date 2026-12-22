from types import NoneType
from typing import Any, List, Union
from enum import Enum

from .error import *

_AST_FUNC_SUPPORTED = {
    # Math functions
    "add",
    "sub",
    "mul",
    "div",
    "mod",

    # Datetime functions (Chapter 4.4)
    "datetime",
    "datetime_to_epoch",
    "datetime_to_epoch_ms",
    "datetime_to_win_ticks",
    "duration",
    "epoch_to_datetime",
    "epoch_ms_to_datetime",
    "hour",
    "minute",
    "second",
    "timezone",
    "win_ticks_to_datetime",
    "year",
    "month",
    "day",

    # Type conversion functions (Chapter 4.5)
    "bool",
    "buffer_from_base64",
    "decode",
    "ipv4",
    "maybe_ipv4",
    "ipv6",
    "maybe_ipv6",
    "join",
    "macadr",
    "maybe_macaddr",
    "number",
    "maybe_number",
    "number8",
    "maybe_number8",
    "number16",
    "maybe_number16",
    "string",

    # String functions (Chapter 4.6)
    "csv",
    "find_substr",
    "keyvalue",
    "length",
    "lower",
    "match",
    "regex",
    "replace",
    "rot13",
    "strip",
    "substr",
    "upper",

    # Workning with Array functions (Chapter 4.7)
    "append",
    "in_list",
    "is_list",
    "remove",

    # Other functions (Chapter 4.8)
    "in_subnet",
    "coalesce",

    # Function working with tables (Chapter 4.9)
    "exec_query",   # Chapter 4.9.2
    "regex_match",   # Chapter 4.9.5
}


class AstExprMathOp(Enum):
    PLUS = "+"
    MINUS = "-"
    TIMES = "*"

    @classmethod
    def from_str(cls, op_str: str) -> "AstExprMathOp":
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
    def from_str(cls, op_str: str) -> "AstExprCompareOp":
        return cls(op_str)

    def __str__(self) -> str:
        return self._value_


class AstExprConditionOp(Enum):
    AND = "and"
    OR = "or"

    @classmethod
    def from_str(cls, op_str: str) -> "AstExprConditionOp":
        if op_str == "&&":
            return cls.AND
        elif op_str == "||":
            return cls.OR

        return cls(op_str)

    def __str__(self) -> str:
        return self._value_


class AstFunc:
    name: str
    args: List[Union["AstExpr", "AstTerm"]]

    def __init__(self, name: str, args: List[Union["AstExpr", "AstTerm"]]) -> None:
        if name not in _AST_FUNC_SUPPORTED:
            raise AstNotFoundException(f"function {name} not found in supported functions")

        self.name = name
        self.args = args

    def __repr__(self) -> str:
        args_str = ", ".join(map(lambda x: str(x), self.args))
        return f"{self.name}({args_str})"


class AstTableFunc(AstFunc):
    table_name: str

    def __init__(self, table_name: str, expr: "AstExpr") -> None:
        self.name = "table_search"
        self.table_name = table_name
        self.args = [expr]

    def __repr__(self) -> str:
        return f"table_search('{self.table_name}') {{ |t| {str(self.args[0])} }}"


class AstArray:
    items: list[Union["AstExpr", "AstTerm"]]

    def __init__(self, items: List[Union["AstExpr", "AstTerm"]]):
        self.items = items

    def __repr__(self) -> str:
        items_str = ", ".join(map(lambda x: str(x), self.items))
        return f"[{items_str}]"


class AstTableColumn:
    name: str

    def __init__(self, name: str):
        self.name = name

    def __repr__(self) -> str:
        return f"column::{self.name}"


class AstId:
    name: str

    def __init__(self, name: str):
        self.name = name

    def __repr__(self) -> str:
        return self.name


class AstConst:
    value: int | bool | str | NoneType

    def __init__(self, value: int | bool | str | NoneType) -> NoneType:
        self.value = value

    def get_invariant_value(self) -> int | bool | str | NoneType:
        value = self.value
        if value is None or not isinstance(value, str):
            return value
        if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
            return "\"" + value[1:-1].replace("\'", "'").replace('"', '\\"') + "\""
        return value

    def get_value(self) -> int | bool | str | NoneType:
        value = self.value
        if value is None or not isinstance(value, str):
            return value
        if len(value) >= 2:
            if value[0] == "'" and value[-1] == "'":
                return value[1:-1].replace("\'", "'")
            elif value[0] == "\"" and value[-1] == "\"":
                return value[1:-1].replace("\\\"", "\"")
        return value

    def __hash__(self):
        return hash((self.value))

    def __eq__(self, other):
        return self.value == other.value

    def __repr__(self) -> str:
        return f"{self.value}"


class AstPropsMixin:
    id: str | None = None
    is_negative: bool = False
    is_negative_logical: bool = False
    is_escaped: bool = False

    def __init__(
            self,
            is_negative: bool = False,
            is_negative_logical: bool = False,
            is_escaped: bool = False,
            id: str | None = None) -> None:
        self.is_negative = is_negative
        self.is_negative_logical = is_negative_logical
        self.is_escaped = is_escaped
        self.id = id

    def set_negative(self) -> None:
        self.is_negative = not self.is_negative

    def set_negative_logical(self) -> None:
        self.is_negative_logical = not self.is_negative_logical

    def set_escaped(self) -> None:
        self.is_escaped = True


class AstTerm(AstPropsMixin):
    node: AstId | AstFunc | AstArray | AstConst | AstTableColumn

    def __init__(
            self,
            node: AstId | AstFunc | AstArray | AstConst | AstTableColumn,
            is_negative: bool = False, is_negative_logical: bool = False, is_escaped: bool = False,
            id: str | None = None
    ) -> None:
        super().__init__(is_negative=is_negative, is_negative_logical=is_negative_logical, is_escaped=is_escaped, id=id)
        self.node = node

    def tree(self) -> dict[str, Any]:
        return {
            "type": self.__class__.__name__,
            "node": str(self.node),
            "is_negative": self.is_negative,
            "is_negative_logical": self.is_negative_logical,
            "is_escaped": self.is_escaped,
        }

    def __repr__(self) -> str:
        result = f"{self.node}"

        if self.is_negative:
            result = f"-({result})"
        elif self.is_negative_logical:
            result = f"!({result})"
        elif self.is_escaped:
            result = f"({result})"

        return result


class AstExpr(AstPropsMixin):
    lhs_node: Union["AstExpr", AstTerm]
    rhs_node: Union["AstExpr", AstTerm]
    op: AstExprCompareOp | AstExprConditionOp | AstExprMathOp

    def __init__(
            self,
            lhs_node: Union["AstExpr", AstTerm],
            op: AstExprCompareOp | AstExprConditionOp | AstExprMathOp,
            rhs_node: Union["AstExpr", AstTerm],
            is_negative: bool = False, is_negative_logical: bool = False, is_escaped: bool = False,
            id: str | None = None
    ) -> None:
        super().__init__(is_negative=is_negative, is_negative_logical=is_negative_logical, is_escaped=is_escaped, id=id)
        self.lhs_node = lhs_node
        self.op = op
        self.rhs_node = rhs_node

    def tree(self) -> dict[str, Any]:
        return {
            "type": self.__class__.__name__,
            "rhs_node": self.rhs_node.tree(),
            "lhs_node": self.lhs_node.tree(),
            "op": str(self.op),
            "is_negative": self.is_negative,
            "is_negative_logical": self.is_negative_logical,
            "is_escaped": self.is_escaped,
        }

    def __repr__(self) -> str:
        result = f"{self.lhs_node} {self.op} {self.rhs_node}"

        if self.is_negative:
            result = f"-({result})"
        elif self.is_negative_logical:
            result = f"!({result})"
        elif self.is_escaped:
            result = f"({result})"

        return result


class AstQuery:
    name: str
    args: List[AstId]
    table: str
    expr: AstExpr | AstTerm | Any

    def __init__(self, name: str, table: str, args: List[AstId], expr: AstExpr | AstTerm | Any) -> None:
        self.name = name
        self.table = table
        self.args = args
        self.expr = expr

    def __repr__(self) -> str:
        args_str = ", ".join(map(lambda x: str(x), self.args))
        return f"query::{self.name}({args_str}){{{self.expr.__repr__()}}}"
