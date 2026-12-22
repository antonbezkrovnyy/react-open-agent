"""Форматная строка EVENTLOG: лексер и парсер (OpenSpec add-eventlog-normalization, задача 2.2)."""

import pytest

from mpsiem_xp_converter.lib.xp_converter import Lexer, Parser
from mpsiem_xp_converter.lib.xp_converter.ast import AstGrokKind


def _tokens(formula: str):
    return [(token.type, token.value) for token in Lexer().tokenize(formula)]


def test_lexer_eventlog_is_format_token() -> None:
    assert _tokens("EVENTLOG = 'EventID=\"4688\"'") == [
        ("EVENTLOG", "EVENTLOG"),
        ("ASSIGN", "="),
        ("STRING", 'EventID="4688"'),
    ]


@pytest.mark.parametrize("format_string", ["XML", "!XML"])
def test_lexer_xml_is_format_token(format_string: str) -> None:
    assert _tokens(f"{format_string} = 'Task'") == [
        ("XML", "XML"), ("ASSIGN", "="), ("STRING", "Task"),
    ]


@pytest.mark.parametrize("pattern", ['EventID="4688"', 'EventID.text="1644"'])
def test_parser_eventlog_grok(pattern: str) -> None:
    program = Parser().parse(Lexer().tokenize(f"EVENTLOG = '{pattern}'\nid = \"PT\"\n"))
    assert program is not None

    assert program.rule.grok.kind == AstGrokKind.EVENTLOG
    assert str(program.rule.grok.kind) == "EVENTLOG"
    assert program.rule.grok.pattern == pattern
