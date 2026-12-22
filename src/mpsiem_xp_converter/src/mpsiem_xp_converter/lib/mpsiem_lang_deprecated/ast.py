
from enum import Enum

from .error import *


class AstFunctionMapper(Enum):
    Datetime = "mpsiem_datetime"
    DatetimeToEpoch = "mpsiem_datetime_to_epoch"
    DatetimeToEpochMs = "mpsiem_datetime_to_epoch_ms"
    DatetimeToWinTicks = "mpsiem_datetime_to_win_ticks"
    Duration = "mpsiem_duration"
    Number = "mpsiem_number"
    Match = "mpsiem_match"
    Regex = "mpsiem_regex"
    Lower = "mpsiem_lower"
    Upper = "mpsiem_upper"
    Substr = "mpsiem_substr"
    Strip = "mpsiem_strip"
    String = "mpsiem_string"
    Length = "mpsiem_length"
    FindSubstr = "mpsiem_find_substr"
    InList = "mpsiem_in_list"
    Join = "mpsiem_join"
    IPAddress = "mpsiem_ip_address"
    MACAddress = "mpsiem_mac_address"
    IPV4 = "mpsiem_ipv4"
    IPV6 = "mpsiem_ipv6"
    Macaddr = "mpsiem_macaddr"
    InSubnet = "mpsiem_in_subnet"
    Bool = "mpsiem_bool"


class AstLogicalOp(Enum):
    AND = "and"
    OR = "or"


class AstCompareOp(Enum):
    EQ = "=="
    NE = "!="
    GT = ">"
    GE = ">="
    LT = "<"
    LE = "<="

    def __str__(self):
        return self._value_


class AstMathOp(Enum):
    PLUS = "+"
    MINUS = "-"
    TIMES = "*"
    DIVIDE = "/"
    MOD = "%"

    def __str__(self):
        return self._value_


class AstType(Enum):
    ANY = "ANY"
    NULL = "NULL"
    BOOLEAN = "BOOLEAN"
    STRING = "STRING"
    NUMBER = "NUMBER"
    DATETIME = "DATETIME"
    ARRAY = "ARRAY"
    IP_ADDRESS = "IP_ADDRESS"
    MAC_ADDRESS = "MAC_ADDRESS"
    UUID = "UUID"

    def __str__(self):
        return self._value_


class AstBoolExpr:
    logical_op = None
    lhs_node = None
    rhs_node = None
    is_negative = False
    ast_type = AstType.BOOLEAN

    def __init__(self, lhs_node, rhs_node, logical_op: AstLogicalOp):
        self.logical_op = logical_op
        self.lhs_node = lhs_node
        self.rhs_node = rhs_node

    def set_negative(self):
        if not self.is_negative:
            self.is_negative = True
        else:
            self.is_negative = False

    def __repr__(self):
        return str({
            "type": self.__class__.__name__,
            "logical_op": self.logical_op,
            "is_negative": self.is_negative,
            "lhs_node": self.lhs_node,
            "rhs_node": self.rhs_node,
        })


class AstCompareExpr:
    compare_op = None
    lhs_node = None
    rhs_node = None
    is_negative = False
    ast_type = AstType.BOOLEAN

    def __init__(self, lhs_node, rhs_node, compare_op: AstCompareOp):
        self.__validate_node_types(lhs_node, rhs_node)

        self.compare_op = compare_op
        self.lhs_node = lhs_node
        self.rhs_node = rhs_node

    def set_negative(self):
        if not self.is_negative:
            self.is_negative = True
        else:
            self.is_negative = False

    def __validate_node_types(self, lhs_node, rhs_node):
        if lhs_node.ast_type == rhs_node.ast_type:
            return
        elif lhs_node.ast_type in [AstType.ANY, AstType.STRING, AstType.NULL]:
            return
        elif rhs_node.ast_type in [AstType.ANY, AstType.STRING, AstType.NULL]:
            return

        raise RuleConverterException(
            f"differend left and right types (left: {lhs_node.ast_type}, right: {rhs_node.ast_type})")

    def __repr__(self):
        return str({
            "type": self.__class__.__name__,
            "compare_op": self.compare_op,
            "is_negative": self.is_negative,
            "lhs_node": self.lhs_node,
            "rhs_node": self.rhs_node,
        })


class AstCompareExprFunc:
    node = None
    is_negative = False

    def __init__(self, node):
        if node.ast_type not in [AstType.ANY, AstType.BOOLEAN]:
            raise RuleConverterException(f"unsupported type for boolean expression {node.ast_type}")
        self.node = node

    def set_negative(self):
        if not self.is_negative:
            self.is_negative = True
        else:
            self.is_negative = False

    def __repr__(self):
        return str({
            "type": self.__class__.__name__,
            "is_negative": self.is_negative,
            "node": self.node,
        })


class AstExpr:
    math_op = None
    lhs_node = None
    rhs_node = None
    is_negative = False
    ast_type = AstType.ANY

    def __init__(self, lhs_node, rhs_node, math_op: AstMathOp):
        self.ast_type = self.__detect_ast_type(lhs_node, rhs_node)
        self.math_op = math_op
        self.lhs_node = lhs_node
        self.rhs_node = rhs_node

    def set_negative(self):
        if self.ast_type not in [AstType.ANY, AstType.NUMBER]:
            raise RuleConverterException(f"unsupported \"-\" operation for type {self.ast_type}")
        if not self.is_negative:
            self.is_negative = True
        else:
            self.is_negative = False

    def is_empty(self):
        if self.lhs_node is None and self.rhs_node is None:
            return True

        return False

    def __detect_ast_type(self, lhs_node, rhs_node):
        if lhs_node.ast_type == AstType.ANY or rhs_node.ast_type == AstType.ANY:
            return AstType.ANY
        elif lhs_node.ast_type in [AstType.NULL, AstType.STRING]:
            return rhs_node.ast_type
        elif rhs_node.ast_type in [AstType.NULL, AstType.STRING]:
            return lhs_node.ast_type
        elif lhs_node.ast_type != rhs_node.ast_type:
            raise RuleConverterException(
                f"differend left and right types (left: {lhs_node.ast_type}, right: {rhs_node.ast_type})")

        return lhs_node.ast_type

    def __repr__(self):
        return str({
            "type": self.__class__.__name__,
            "math_op": self.math_op,
            "ast_type": self.ast_type,
            "is_negative": self.is_negative,
            "lhs_node": self.lhs_node,
            "rhs_node": self.rhs_node,
        })


class AstExprOperand:
    node = None
    is_negative = False
    ast_type = AstType.ANY

    def __init__(self, node):
        if isinstance(node, (AstFunc, AstExpr, AstConst, AstConstID)):
            self.ast_type = node.ast_type
        else:
            self.ast_type = AstType.ANY

        self.node = node

    def set_negative(self):
        if self.ast_type not in [AstType.ANY, AstType.NUMBER]:
            raise RuleConverterException(f"unsupported \"-\" operation for type {self.ast_type}")
        if not self.is_negative:
            self.is_negative = True
        else:
            self.is_negative = False

        return False

    def __repr__(self):
        return str({
            "type": self.__class__.__name__,
            "ast_type": self.ast_type,
            "is_negative": self.is_negative,
            "node": self.node,
        })


class AstFunc:
    name: AstFunctionMapper
    arguments: list = []
    ast_type = AstType.ANY

    def __init__(self, name, arguments, ast_type):
        self.name = name
        self.arguments = arguments
        self.ast_type = ast_type

    def __repr__(self):
        return str({
            "type": self.__class__.__name__,
            "name": self.name,
            "arguments": self.arguments,
            "ast_type": self.ast_type,
        })


class AstConst:
    value = None
    ast_type = AstType.ANY

    def __init__(self, ast_type: AstType, value=None):
        self.ast_type = ast_type
        self.value = value

    def __repr__(self):
        return str({
            "type": self.__class__.__name__,
            "ast_type": self.ast_type,
            "value": self.value,
        })


class AstConstID:
    value = None
    ast_type = AstType.ANY

    def __init__(self, ast_type: AstType, value=None):
        self.ast_type = ast_type
        self.value = value

    def __repr__(self):
        return str({
            "type": self.__class__.__name__,
            "ast_type": self.ast_type,
            "value": self.value,
        })


AST_TYPED_CLASSES = (AstConst, AstConstID, AstFunc, AstExpr, AstExprOperand, AstBoolExpr, AstCompareExpr)
