"""Тесты обработки qhandler-запросов в правилах корреляции.

Проверяют, что:
- правило с qhandler конвертируется успешно (не падает с ошибкой);
- после конвертации обычные query остаются, а qhandler-query отсутствуют;
- в фильтре `and exec_query(<qhandler>, ...)` ветка отпадает, остальное сохраняется;
- постфиксная индексация результата `exec_query(...)["$key"]` не ломает разбор;
- границы query с вложенными фигурными скобками определяются корректно.
"""

import re

import pytest

from mpsiem_xp_converter import (
    ConversionStatus,
    CorrRulesInput,
    convert_corr_rules,
    dump_corr_rules_to_string,
)
from mpsiem_xp_converter.converter import (
    _RE_QUERY_FILTER,
    _build_correlation_queries,
    _get_correlation_formula_blocks,
)


def _convert(formula: str, tables: list[str]):
    data = {
        "tables": [{"name": name} for name in tables],
        "macros": [],
        "rules": [{"id": "1", "name": "R", "formula": formula}],
    }
    return convert_corr_rules(CorrRulesInput.parse_obj(data))


def _query_names(formula: str, tables: list[str]) -> list[str]:
    """Возвращает имена запросов, которые _build_correlation_queries сохранил.

    Вычистка комментариев повторяет то, что convert_corr_rules делает до
    вызова _build_correlation_queries.
    """
    formula = re.sub(r"^\s*#.*$", "", formula, flags=re.MULTILINE)
    return [
        q.name
        for q in _build_correlation_queries(formula, "R", {}, tables)
    ]


def test_rule_with_qhandler_converts_successfully():
    formula = """query QPlain($a) from Bad_Hosts {
    host == $a
}

query QWith($a) from Bad_Hosts {
    host == $a
}
    qhandler {
        $importance = importance
    }
    limit 5
    skip 2

event E:
    filter {
        event_src.ip == "127.0.0.1"
        and datafield1 == "some_text"
        and exec_query("QPlain", [event_src.host])
        and exec_query("QWith", [event_src.host])
    }
"""
    output = _convert(formula, ["Bad_Hosts"])
    assert output.results[0].status == ConversionStatus.SUCCESS
    assert output.results[0].filters[0].status == ConversionStatus.SUCCESS
    assert output.results[0].filters[0].error_message is None


def test_qhandler_query_dropped_plain_query_kept():
    formula = """query QPlain($a) from Bad_Hosts {
    host == $a
}

query QWith($a) from Bad_Hosts {
    host == $a
}
    qhandler {
        $importance = importance
    }

event E:
    filter {
        event_src.ip == "127.0.0.1"
        and exec_query("QPlain", [event_src.host])
        and exec_query("QWith", [event_src.host])
    }
"""
    body = dump_corr_rules_to_string(_convert(formula, ["Bad_Hosts"]))
    assert "event_src_ip" in body
    assert "mp_table_search" in body
    # qhandler-запрос не конвертируется в поиск по таблице
    assert body.count("mp_table_search") == 1


def test_filter_tail_kept_when_qhandler_exec_query_dropped():
    formula = """query QWith($a) from Bad_Hosts {
    host == $a
}
    qhandler {
        $importance = importance
    }

event E:
    filter {
        event_src.ip == "127.0.0.1"
        and datafield1 == "some_text"
        and exec_query("QWith", [event_src.host])
    }
"""
    body = dump_corr_rules_to_string(_convert(formula, ["Bad_Hosts"]))
    assert "event_src_ip" in body
    assert "datafield1" in body
    assert "mp_table_search" not in body


def test_indexed_exec_query_dropped_without_error():
    formula = """query QWith($a) from Bad_Hosts {
    host == $a
}
    qhandler {
        $importance = importance
    }

event E:
    filter {
        event_src.ip == "127.0.0.1"
        and datafield1 == "some_text"
        and exec_query("QWith", [event_src.host])["$importance"] != null
    }
"""
    output = _convert(formula, ["Bad_Hosts"])
    assert output.results[0].status == ConversionStatus.SUCCESS
    assert output.results[0].filters[0].status == ConversionStatus.SUCCESS

    body = dump_corr_rules_to_string(output)
    assert "event_src_ip" in body
    assert "datafield1" in body
    assert "mp_table_search" not in body


@pytest.mark.parametrize(
    "formula, expected",
    [
        # обычный query без qhandler — сохраняется
        (
            "query A($x) from T {\n    host == $x\n}\n",
            ["A"],
        ),
        # query с qhandler сразу после } — отбрасывается
        (
            "query A($x) from T {\n    host == $x\n}\n    qhandler {\n        $a = b\n    }\n",
            [],
        ),
        # qhandler с limit/skip — отбрасывается
        (
            "query A($x) from T {\n    host == $x\n}\n    qhandler {\n        $a = b\n    }\n    limit 5\n    skip 2\n",
            [],
        ),
        # qhandler без limit/skip — отбрасывается
        (
            "query A($x) from T {\n    host == $x\n}\n    qhandler {\n        $a = b\n    }\n",
            [],
        ),
        # два query подряд, qhandler относится только ко второму
        (
            "query A($x) from T {\n    host == $x\n}\n\nquery B($x) from T {\n    host == $x\n}\n    qhandler {\n        $a = b\n    }\n",
            ["A"],
        ),
        # qhandler через пустые строки и комментарий
        (
            "query A($x) from T {\n    host == $x\n}\n\n# comment\n    qhandler {\n        $a = b\n    }\n",
            [],
        ),
    ],
)
def test_query_extraction_with_and_without_qhandler(formula, expected):
    assert _query_names(formula, ["T"]) == expected


@pytest.mark.parametrize(
    "formula, expected",
    [
        # вложенные скобки в условии — границы query определяются корректно
        (
            "query Q($x) from T {\n    (host == $x) or (fqdn == $x)\n}\n",
            ["Q"],
        ),
        # вложенный блок с несколькими уровнями
        (
            "query Q($x) from T {\n    a == $x and (\n        b == 1 or (\n            c == 2 and d == 3\n        )\n    )\n}\n",
            ["Q"],
        ),
        # фигурные скобки внутри строкового литерала — не считаются границей
        (
            'query Q($x) from T {\n    regex_match($x, column::p)\n}\n',
            ["Q"],
        ),
        # два query с вложенными скобками и qhandler у второго
        (
            "query A($x) from T {\n    (host == $x)\n}\n\nquery B($x) from T {\n    (fqdn == $x)\n}\n    qhandler {\n        $a = b\n    }\n",
            ["A"],
        ),
    ],
)
def test_query_boundaries_with_nested_braces(formula, expected):
    assert _query_names(formula, ["T"]) == expected


def test_get_correlation_formula_blocks_returns_close_brace_position():
    formula = "query A($x) from T {\n    host == $x\n}\n    qhandler {\n        $a = b\n    }\n"
    blocks = _get_correlation_formula_blocks(formula, _RE_QUERY_FILTER)
    assert len(blocks) == 1
    block, match, close_pos = blocks[0]
    # close_pos указывает на закрывающую } тела query
    assert formula[close_pos] == "}"
    # тело блока не включает скобки
    assert "{" not in block and "}" not in block
    # tail после } начинается с qhandler
    assert formula[close_pos + 1:].lstrip().startswith("qhandler")


def test_qhandler_query_with_limit_skip_still_dropped():
    """limit/skip после qhandler не меняют решение об отбрасывании."""
    formula = """query QWith($a) from Bad_Hosts {
    host == $a
}
    qhandler {
        $importance = importance
    }
    limit 10
    skip 3

event E:
    filter {
        event_src.ip == "127.0.0.1"
        and exec_query("QWith", [event_src.host])
    }
"""
    body = dump_corr_rules_to_string(_convert(formula, ["Bad_Hosts"]))
    assert "event_src_ip" in body
    assert "mp_table_search" not in body

