from sly import Lexer as SlyLexer

from .error import *


class Lexer(SlyLexer):
    tokens = {
        AND, OR, NOT,  # Condition tokens
        EQ, NE, GT, GE, LE, LT,  # Compration tokens
        NULL, NUMBER, BOOLEAN, STRING,  # Const tokens
        PLUS, MINUS, TIMES,  # Math tokens
        ID_FILTER, ID_TABLE, ID_COLUMN, ID,  # Identification tokens
    }

    literals = {'(', ')', '[', ']', '{', '}', ','}

    ignore = ' \t\r'
    ignore_comment = r'\#.*'
    ignore_newline = r'\n+'

    # Condition tokens
    AND = r'and\b|&&'
    OR = r'or\b|\|\|'
    NOT = r'not\b'

    # Compration tokens
    EQ = r'=='
    NE = r'!='
    GE = r'(?:>=)|(?:=>)'
    LE = r'(?:<=)|(?:=<)'
    GT = r'>'
    LT = r'<'

    # Const tokens
    NULL = r'null'
    NUMBER = r'-?\d+'
    BOOLEAN = r'true|false'
    STRING = r'"(\\.|[^"\\])*"|\'(\\.|[^\'\\])*\''

    # Math tokens
    PLUS = r'\+'
    MINUS = r'-'
    TIMES = r'\*'

    # Identification tokens
    ID_TABLE = r'\$?table::[a-zA-Z_][a-zA-Z0-9_.]*'
    ID_FILTER = r'\$?filter::[a-zA-Z_][a-zA-Z0-9_.]*'
    ID_COLUMN = r'\$?column::[a-zA-Z_][a-zA-Z0-9_.]*'
    ID = r'\$?[a-zA-Z_][a-zA-Z0-9_.:]*'
