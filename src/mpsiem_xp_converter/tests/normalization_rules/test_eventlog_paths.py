"""Пути к значениям события в EVENTLOG-формуле (OpenSpec add-eventlog-normalization, задачи 4.2, 9.1).

VRL сценариев проверяется golden-случаями в test_norm_rules.yml, здесь — что EVENTLOG-формула
переводится так же, как JSON-формула, и сценарий «Незакрытая скобка в пути» через фасад.
"""

import pytest

from mpsiem_xp_converter import ConversionStatus, NormRuleInput, NormRulesInput, convert_norm_rules


def _convert(formula: str):
    output = convert_norm_rules(NormRulesInput(rules=[NormRuleInput(id="1", name="rule", formula=formula)]))
    return output.results[0], output.rules


@pytest.mark.parametrize("body", [
    "x = $Provider.Name\n",
    "x = $Provider.Name[\"x\"]\n",
    "x = $Data[\"X\"]\ny = $Data[16]\nz = $UserData[\"a\"][\"b\"]\n",
    "$kv = keyvalue($Data[\"X\"], \",\", \"=\")\nx = $kv[\"cn\"]\ny = $kv.cn\n",
    "$Provider.Name = \"x\"\nx = $Provider.Name\ny = $Provider[\"Name\"]\n",
    "COND = $Provider.Name == \"a\" and $Provider[\"Name\"] == \"b\"\nx = 1\n",
])
def test_eventlog_translates_as_json(body: str) -> None:
    """Точка — часть имени переменной, как в MP SIEM: EVENTLOG и JSON дают один и тот же VRL."""
    eventlog_result, eventlog_rules = _convert(f"EVENTLOG = 'EventID=\"1\"'\n{body}")
    json_result, json_rules = _convert(f"JSON = 'EventID=\"1\"'\n{body}")

    assert eventlog_result.status == json_result.status == ConversionStatus.SUCCESS
    eventlog_info, json_info = eventlog_rules[0].rule_info, json_rules[0].rule_info
    assert eventlog_info.grok.kind == "EVENTLOG"
    assert (eventlog_info.condition, eventlog_info.body) == (json_info.condition, json_info.body)


def test_unclosed_bracket_in_path_fails() -> None:
    """Сценарий «Незакрытая скобка в пути»."""
    result, rules = _convert("EVENTLOG = 'EventID=\"1\"'\nx = $Data[\"X\"\n")

    assert result.status == ConversionStatus.FAILURE
    assert result.error_message.startswith("Возникла непредвиденная ошибка при конвертации правила: ")
    assert rules == []
