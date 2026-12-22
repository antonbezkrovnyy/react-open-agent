import re
from sly import Lexer as SlyLexer

from .error import *


# Exact XP keywords cannot be bare slash keys. Prefixes and dotted names are
# still keys (anderson, true.child); @attributes do not have this restriction.
_SLASH_KEYWORDS = {
    'and', 'or', 'not', 'if', 'then', 'elif', 'else', 'endif',
    'switch', 'case', 'endswitch', 'drop', 'subformula', 'endsubformula',
    'null', 'TEXT', 'TABULAR', 'JSON', 'EVENTLOG', 'XML', 'COND',
}


def parse_slash_index(text: str) -> int:
    if re.fullmatch(r'[0-9]+', text) is None:
        raise UnsupportedException(f"Недопустимый сегмент доступа через '/': '{text}'")
    number = text.lstrip('0') or '0'
    if len(number) > 19 or (len(number) == 19 and number > '9223372036854775807'):
        raise UnsupportedException("Доступ через '/': целочисленный индекс вне диапазона i64")
    return int(number)


class Lexer(SlyLexer):
    tokens = {
        ASSIGN,  # type: ignore
        EQ, NE, GT, GE, LE, LT,  # type: ignore
        AND, OR, NOT,  # type: ignore
        PLUS, MINUS, TIMES,  # type: ignore
        IF, THEN, ELIF, ELSE, ENDIF,  # type: ignore
        SWITCH, CASE, ENDSWITCH,  # type: ignore
        DROP,  # type: ignore
        TABULAR, JSON, EVENTLOG, XML,  # type: ignore
        TEXT, COND,  # type: ignore
        # SUBMESSAGE,
        SUBFORMULA, ENDSUBFORMULA,  # type: ignore
        NULL, NUMBER, BOOLEAN, STRING, FIELD, ROOT, ID,  # type: ignore
        SLASH_SEGMENT,  # type: ignore
    }

    literals = {'(', ')', '[', ']', '{', '}', ','}

    ignore = ' \t\r'
    ignore_comment = r'\#.*'
    ignore_newline = r'\n+'

    EQ = r'=='

    @_(r'(?:!=)|(?:=!)')  # type: ignore
    def NE(self, t):
        t.value = "!="
        return t

    @_(r'(?:>=)')  # type: ignore
    def GE(self, t):
        t.value = ">="
        return t

    @_(r'(?:<=)|(?:=<)')  # type: ignore
    def LE(self, t):
        t.value = "<="
        return t

    GT = r'>'
    LT = r'<'

    # XP identifiers such as original_time and not.flag must stay whole.
    @_(r'and(?![a-zA-Z0-9_.])|&&')  # type: ignore
    def AND(self, t):
        t.value = "and"
        return t

    @_(r'or(?![a-zA-Z0-9_.])|\|\|')  # type: ignore
    def OR(self, t):
        t.value = "or"
        return t

    NOT = r'not(?![a-zA-Z0-9_.])'

    ASSIGN = r'='

    PLUS = r'\+'
    MINUS = r'-'
    TIMES = r'\*'

    @_(r'/(?:[ \t\r\n]|\#[^\n]*\n)*@?[a-zA-Z0-9_][a-zA-Z0-9_.]*')  # type: ignore
    def SLASH_SEGMENT(self, t):
        # Consume a whole atom before validation: /1abc and /1.0 must fail,
        # not become an integer selector followed by another instruction.
        # Keeping the slash with its key avoids the legacy keyword-prefix
        # rules splitting valid names such as /anderson into AND + ID.
        # Requiring the newline after a comment avoids ambiguous partitions
        # of a terminal ####... comment and exponential regex backtracking.
        segment = re.sub(r'^/(?:[ \t\r\n]|\#[^\n]*\n)*', '', t.value)
        if re.fullmatch(r'[0-9]+', segment):
            t.value = parse_slash_index(segment)
        else:
            if (not re.fullmatch(r'@?[a-zA-Z_][a-zA-Z0-9_.]*', segment)
                    or segment in _SLASH_KEYWORDS or segment.lower() in ('true', 'false', 'null')):
                raise UnsupportedException(f"Недопустимый сегмент доступа через '/': '{segment}'")
            t.value = segment
        return t

    IF = r'if'
    THEN = r'then'
    ELIF = r'elif'
    ELSE = r'else'
    ENDIF = r'endif'

    SWITCH = r'switch'
    CASE = r'case'
    ENDSWITCH = r'endswitch'

    COND = r'!COND|COND'
    # SUBMESSAGE = r'submessage'
    SUBFORMULA = r'subformula'
    ENDSUBFORMULA = r'endsubformula'
    DROP = r'drop'

    @_(r'!TEXT|TEXT')  # type: ignore
    def TEXT(self, t):
        t.value = "TEXT"
        return t

    @_(r'!TABULAR|TABULAR')  # type: ignore
    def TABULAR(self, t):
        t.value = "TABULAR"
        return t

    @_(r'!JSON|JSON')  # type: ignore
    def JSON(self, t):
        t.value = "JSON"
        return t

    @_(r'!EVENTLOG|EVENTLOG')  # type: ignore
    def EVENTLOG(self, t):
        t.value = "EVENTLOG"
        return t

    @_(r'!XML|XML')  # type: ignore
    def XML(self, t):
        t.value = "XML"
        return t

    @_(r'null')  # type: ignore
    def NULL(self, t):
        t.value = None
        return t

    @_(r'-?\d+')  # type: ignore
    def NUMBER(self, t):
        # Keep spelling until the parser knows the numeric context. A slash
        # suffix validates i64 before int(), including very long leading zeros.
        return t

    @_(r'(?:[Tt][Rr][Uu][Ee])|[Ff][Aa][Ll][Ss][Ee]')  # type: ignore
    def BOOLEAN(self, t):
        t.value = t.value.lower() == "true"
        return t

    @_(r'"(\\.|[^"\\])*"|\'(\\.|[^\'\\])*\'')  # type: ignore
    def STRING(self, t):
        _str = re.sub(r'\s+', r' ', t.value)
        t.value = eval(_str)
        return t

    # `.c.d` after an expression (`$a["b"].c.d`) is not XP: MP SIEM does not compile it.
    # Without this token `.c` would lex as an ID and silently start a new statement; an ID never starts with a dot
    @_(r'\.[a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)*')  # type: ignore
    def FIELD(self, t):
        # the lexer does not count lines (`lineno` stays 1), so the line comes from the token position
        line = self.text.count("\n", 0, t.index) + 1
        keys = "".join(f'["{segment}"]' for segment in t.value[1:].split("."))
        raise UnsupportedException(
            f"Неподдерживаемое обращение к полю через точку '{t.value}' в строке {line}; "
            f"используйте ключ в скобках: {keys}"
        )

    @_(r'(?:\$?[a-zA-Z0-9_][a-zA-Z0-9_.]*)|(?:\$)')  # type: ignore
    def ID(self, t):
        if t.value == "$":
            t.type = "ROOT"
        return t

    def error(self, t):
        raise ConverterException(f"Illegal character \"{t.value[0]}\" at index {self.index} in \"{t.value[0:20]}\"")
