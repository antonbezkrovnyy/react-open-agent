"""Поле через точку после выражения: `$a["b"].c` (OpenSpec add-eventlog-normalization, задачи 3.1, 9.2, 10.1).

MP SIEM такую запись не компилирует, конвертер отвечает `failure`. Здесь — лексер и все сценарии
требования «Поле через точку после выражения» через фасад.
"""

import pytest

from mpsiem_xp_converter import ConversionStatus, NormRuleInput, NormRulesInput, convert_norm_rules
from mpsiem_xp_converter.lib.xp_converter import Lexer, UnsupportedException


def _token_types(formula: str):
    return [(token.type, token.value) for token in Lexer().tokenize(formula)]


def _field_error(field: str, line: int, keys: str) -> str:
    return (f"Возникла ошибка при конвертации правила: Неподдерживаемое обращение к полю через точку "
            f"'{field}' в строке {line}; используйте ключ в скобках: {keys}")


def test_lexer_rejects_field_after_index() -> None:
    with pytest.raises(UnsupportedException, match=r"'\.c\.d' в строке 1; используйте ключ в скобках: \[\"c\"\]\[\"d\"\]"):
        _token_types('$a["b"].c.d')


@pytest.mark.parametrize("identifier", ["$a.b", "event_src.title", "object.process.parent.name", "$x1"])
def test_lexer_identifier_with_dots_stays_single_id(identifier: str) -> None:
    assert _token_types(identifier) == [("ID", identifier)]


@pytest.mark.parametrize("formula, error", [
    pytest.param("JSON = ''\nx = $a[\"b\"].c\n", _field_error(".c", 2, '["c"]'), id="after-index-json-body"),
    pytest.param("JSON = ''\nx = 1\ny = $a[\"b\"].c.d\n", _field_error(".c.d", 3, '["c"]["d"]'), id="several-fields"),
    pytest.param("JSON = ''\nCOND = $a[\"b\"].c == \"x\"\nmsgid = 1\n", _field_error(".c", 2, '["c"]'),
                 id="after-index-json-cond"),
    pytest.param("EVENTLOG = 'EventID=\"1\"'\nx = $Data[\"X\"].text\n", _field_error(".text", 2, '["text"]'),
                 id="after-index-eventlog"),
    pytest.param("TEXT = '{$a=WORD}'\n$m = keyvalue($a, \",\", \"=\")\nx = $m[\"k\"].v\n", _field_error(".v", 3, '["v"]'),
                 id="after-index-local"),
    pytest.param("JSON = ''\nx = lower($a).c\n", _field_error(".c", 2, '["c"]'), id="after-function"),
    pytest.param("TEXT = '{$a=WORD}'\nmsgid = $a\n.c\n", _field_error(".c", 3, '["c"]'), id="next-line"),
    pytest.param("TEXT = '{$a=WORD}'\n.c = 1\n", _field_error(".c", 2, '["c"]'), id="no-expression"),
    pytest.param("TEXT = '{$a=WORD}'\nif $a == 1 then .c = 1 endif\n", _field_error(".c", 2, '["c"]'),
                 id="no-expression-after-then"),
])
def test_field_after_expression_fails(formula: str, error: str) -> None:
    _assert_field_failure(formula, error)


# Пробы MP SIEM (KBT 28.0.659) из design.md, «Сверка с MP SIEM»: на каждую MP SIEM отвечает
# ошибкой компиляции `token recognition error at: '.'`
@pytest.mark.parametrize("formula, error", [
    pytest.param("EVENTLOG = 'EventID=\"4688\"'\ndatafield1 = $UserData[\"a\"].b\nid = \"probe\"\n",
                 _field_error(".b", 2, '["b"]'), id="eventlog-index"),
    pytest.param("EVENTLOG = 'EventID=\"4688\"'\ndatafield1 = lower($Channel).c\nid = \"probe\"\n",
                 _field_error(".c", 2, '["c"]'), id="eventlog-function"),
    pytest.param("EVENTLOG = 'EventID=\"4688\"'\ndatafield1 = $Channel\n.c\nid = \"probe\"\n",
                 _field_error(".c", 3, '["c"]'), id="eventlog-next-line"),
    pytest.param("JSON = ''\ndatafield1 = $a[\"b\"].c\nid = \"probe\"\n", _field_error(".c", 2, '["c"]'), id="json-index"),
])
def test_mp_probe_field_after_expression_fails(formula: str, error: str) -> None:
    _assert_field_failure(formula, error)


def test_field_in_string_or_comment_is_not_a_field() -> None:
    formula = "JSON = ''\n# $a[\"b\"].c in a comment\nx = \"$a[\\\"b\\\"].c\"\n"
    output = convert_norm_rules(NormRulesInput(rules=[NormRuleInput(id="1", name="rule", formula=formula)]))

    assert output.results[0].status == ConversionStatus.SUCCESS, output.results[0].error_message


def _assert_field_failure(formula: str, error: str) -> None:
    output = convert_norm_rules(NormRulesInput(rules=[NormRuleInput(id="1", name="rule", formula=formula)]))

    assert output.results[0].status == ConversionStatus.FAILURE
    assert output.results[0].error_message == error
    assert output.rules == []
