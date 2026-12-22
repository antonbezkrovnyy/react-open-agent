"""EVENTLOG, TEXT and XML subformulas through the public facade and CLI."""

import json
from pathlib import Path
from typing import List

import yaml

from eventlog_fixtures import load_eventlog_fixtures
from mpsiem_xp_converter import (
    ConversionStatus,
    NormRuleInput,
    NormRulesInput,
    convert_norm_rules,
    dump_norm_rules,
    dump_norm_rules_to_string,
)
from mpsiem_xp_converter.cli import main
from paths import FIXTURES_DIR


def _convert(input_data: NormRulesInput):
    output = convert_norm_rules(input_data)
    document = yaml.safe_load(dump_norm_rules_to_string(output))
    return output.results, document["rules"]


def test_fixtures_4688_and_4698() -> None:
    input_data = load_eventlog_fixtures("4688_A_new_process_has_been_created", "4698_A_scheduled_task_was_created")

    results, rules = _convert(input_data)

    assert [(result.id, result.name) for result in results] == [(rule.id, rule.name) for rule in input_data.rules]
    assert results[0].status == ConversionStatus.SUCCESS
    assert results[0].error_message is None
    assert results[1].status == ConversionStatus.SUCCESS
    assert results[1].error_message is None

    assert [rule["uuid"] for rule in rules] == ["PT-NF-1841", "PT-NF-1844"]
    assert rules[0]["name"] == "Microsoft/Windows/eventlog/Common/Security/4688_A_new_process_has_been_created"
    assert rules[0]["subformulas"] is None
    assert rules[0]["rule_info"]["grok"] == {"kind": "EVENTLOG", "pattern": 'EventID="4688"'}
    assert rules[0]["rule_info"]["condition"]
    assert rules[0]["rule_info"]["body"]


def test_eventlog_with_xml_subformula_among_working_rules() -> None:
    """Сценарий «EVENTLOG-формула с подформулой !XML среди рабочих» спеки normalization-rules."""
    formula_4698 = (
        "EVENTLOG = 'EventID=\"4698\"'\n"
        "submessage(\"XML\", \"options_in_XML\", $Data[\"TaskContent\"])\n"
        "subformula 'options_in_XML'\n"
        "    !XML = 'Task'\n"
        "    object.vendor = lower($Task[\"RegistrationInfo\"][\"Author\"][0])\n"
        "endsubformula\n"
        "id = \"PT_4698\"\n"
    )
    input_data = NormRulesInput(rules=[
        NormRuleInput(id="4688", name="4688", formula="EVENTLOG = 'EventID=\"4688\"'\nid = \"PT_4688\"\n"),
        NormRuleInput(id="4698", name="4698", formula=formula_4698),
    ])

    results, rules = _convert(input_data)

    assert [(result.id, result.status, result.error_message) for result in results] == [
        ("4688", ConversionStatus.SUCCESS, None),
        ("4698", ConversionStatus.SUCCESS, None),
    ]
    assert [(rule["uuid"], rule["rule_info"]["grok"]["kind"]) for rule in rules] == [("4688", "EVENTLOG"), ("4698", "EVENTLOG")]


def test_fixture_1644_with_text_subformulas() -> None:
    """Задача 5.2: EVENTLOG-формула 1644 с двумя TEXT-подформулами ip_port.

    name правила в YAML — имя правила на входе, а не имя подформулы.
    """
    input_data = load_eventlog_fixtures("1644_ldap_query")

    results, rules = _convert(input_data)

    assert [(result.id, result.status, result.error_message) for result in results] == [
        ("PT-NF-2110", ConversionStatus.SUCCESS, None),
    ]
    assert [(rule["uuid"], rule["name"]) for rule in rules] == [("PT-NF-2110", input_data.rules[0].name)]
    assert rules[0]["rule_info"]["grok"] == {"kind": "EVENTLOG", "pattern": 'EventID.text="1644"'}
    assert list(rules[0]["subformulas"]) == ["ip_port"]
    assert [description["grok"] for description in rules[0]["subformulas"]["ip_port"]] == [
        {"kind": "TEXT", "pattern": "{src.ip=IPV4}:{src.port=NUMBER}"},
        {"kind": "TEXT", "pattern": "[{src.ip=IPV6}]:{src.port=NUMBER}"},
    ]


def test_syntax_error_in_subformula_fails_whole_formula() -> None:
    """Сценарий «Синтаксическая ошибка в подформуле» спеки normalization-rules."""
    formula = "subformula \"s\"\nTEXT = '{$a=WORD}'\nx = = 1\nendsubformula\nJSON = ''\ny = 1\n"

    results, rules = _convert(NormRulesInput(rules=[NormRuleInput(id="1", name="rule", formula=formula)]))

    assert results[0].status == ConversionStatus.FAILURE
    assert results[0].error_message is not None
    assert results[0].error_message.startswith(
        "Возникла непредвиденная ошибка при конвертации правила: Unexpected token 'ASSIGN'")
    assert rules == []


# --- Сквозная проверка на tests/fixtures/_inputs/input_normalization.json (задача 6.1) ---

INPUT_NORMALIZATION = FIXTURES_DIR / "_inputs" / "input_normalization.json"
EVENTLOG_RULE_IDS = ["PT-NF-1841", "PT-NF-1844", "PT-NF-2110"]


def _check_end_to_end(input_data: NormRulesInput, results: List[dict], document: dict) -> None:
    """Каждая входная формула есть в результатах; правила EVENTLOG имеют прежнюю структуру правила."""
    assert [(result["id"], result["name"]) for result in results] == \
        [(rule.id, rule.name) for rule in input_data.rules]

    assert list(document) == ["appendix", "rules"]
    successful_ids = [result["id"] for result in results if result["status"] == "success"]
    assert [rule["uuid"] for rule in document["rules"]] == [
        rule_id for rule_id in successful_ids if rule_id != "76754620-3925-4074-8fb7-9261b364d923"  # appendix.xp
    ]

    failed = {result["id"]: result["error_message"] for result in results if result["status"] == "failure"}
    assert failed == {}

    eventlog_rules = [rule for rule in document["rules"] if rule["rule_info"]["grok"]["kind"] == "EVENTLOG"]
    assert [rule["uuid"] for rule in eventlog_rules] == EVENTLOG_RULE_IDS
    for rule in eventlog_rules:
        assert list(rule) == ["name", "uuid", "subformulas", "rule_info"]
        assert list(rule["rule_info"]) == ["grok", "condition", "body"]
        assert list(rule["rule_info"]["grok"]) == ["kind", "pattern"]
        assert isinstance(rule["rule_info"]["condition"], str)
        assert isinstance(rule["rule_info"]["body"], str)
    assert eventlog_rules[0]["rule_info"]["grok"] == {"kind": "EVENTLOG", "pattern": 'EventID="4688"'}
    assert eventlog_rules[0]["subformulas"] is None
    assert eventlog_rules[2]["rule_info"]["grok"] == {"kind": "EVENTLOG", "pattern": 'EventID.text="1644"'}
    assert list(eventlog_rules[2]["subformulas"]) == ["ip_port"]


def test_library_end_to_end_with_eventlog(tmp_path: Path) -> None:
    """Библиотека: convert_norm_rules + dump_norm_rules (вызов как в Venus)."""
    input_data = NormRulesInput.parse_obj(json.loads(INPUT_NORMALIZATION.read_text(encoding="utf-8")))
    output_path = tmp_path / "norm_rules_siem.yml"

    output = convert_norm_rules(input_data)
    dump_norm_rules(output, output_path)

    document = yaml.safe_load(output_path.read_text(encoding="utf-8"))
    _check_end_to_end(input_data, [result.dict() for result in output.results], document)
    assert [result.status for result in output.results] == \
        [ConversionStatus.SUCCESS] * 7


def test_cli_end_to_end_with_eventlog(tmp_path: Path) -> None:
    """CLI: dump --type normalization --input ... --output ... --results ... (вызов как в mars)."""
    input_data = NormRulesInput.parse_obj(json.loads(INPUT_NORMALIZATION.read_text(encoding="utf-8")))
    output_path = tmp_path / "rules.yml"
    results_path = tmp_path / "results.json"

    assert main([
        "dump", "--type", "normalization",
        "--input", str(INPUT_NORMALIZATION),
        "--output", str(output_path),
        "--results", str(results_path),
    ]) == 0

    results_document = json.loads(results_path.read_text(encoding="utf-8"))
    assert list(results_document) == ["results"]
    _check_end_to_end(input_data, results_document["results"], yaml.safe_load(output_path.read_text(encoding="utf-8")))
