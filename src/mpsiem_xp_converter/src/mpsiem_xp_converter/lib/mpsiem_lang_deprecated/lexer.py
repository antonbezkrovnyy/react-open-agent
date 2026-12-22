from sly import Lexer

from .error import *


class MPSiemLexer(Lexer):
    tokens = {
        EQ, NE, GT, GE, LE, LT,
        AND, OR, NOT,
        PLUS, MINUS, TIMES,
        NULL, NUMBER, BOOLEAN, ID_TABLE, ID_FILTER, ID, STRING,
    }

    literals = {'(', ')', '[', ']', '{', '}', ','}

    ignore = " \t\r\n"
    ignore_comment = r'\#.*'

    # COMPARE TOKENS
    EQ = r'=='
    NE = r'!='
    GE = r'>='
    LE = r'<='
    GT = r'>'
    LT = r'<'

    # MATH TOKENS
    PLUS = r'\+'
    MINUS = r'-'
    TIMES = r'\*'

    # LOGICAL TOKENS
    AND = r'and|&&'
    OR = r'or|\|\|'
    NOT = r'not'

    # BASIC TYPES TOKENS
    NULL = r'null'
    NUMBER = r'-?\d+'
    BOOLEAN = r'true|false'
    ID_TABLE = r'table::[a-zA-Z_][a-zA-Z0-9_.]*'
    ID_FILTER = r'filter::[a-zA-Z_][a-zA-Z0-9_.]*'
    ID = r'\$?[a-zA-Z_][a-zA-Z0-9_.:]*'
    STRING = r'\"(\\.|[^"\\])*\"|\'(\\.|[^\'\\])*\''

    def error(self, t):
        raise RuleConverterException(f"Illegal character {t.value[0]}")
