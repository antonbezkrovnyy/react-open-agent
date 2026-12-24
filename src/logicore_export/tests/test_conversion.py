import pytest
import yaml

from logicore_export import convert_formulas


GOOD_FORMULA = "TEXT = '{$a=WORD}'\nmsgid = $a\n"
ANOTHER_GOOD_FORMULA = "TEXT = '{$b=WORD}'\nreason = $b\n"
RUBACKUP_FORMULA = """TEXT = '{event_src.ip=IPV4|event_src.ip=IPV6|event_src.hostname=HOSTNAME} RuBackup: CEF:{NUMBER}|RuBackup|RuBackup|{$version=UNTIL("|")}{msgid="603"}|Pool group deleted|{NUMBER}|{$kv=KEYVALUE(" ", "=", "")}'

subject = "account"
action = "remove"
object = "resource"
status = "success"
subject.account.name = $kv["user"]
object.type = "pool group"
src.ip = csv($kv["src"], "/", "")[0]
time = $kv["eventTime"]
importance = "info"
event_src.vendor = "astra"
event_src.title = "rubackup"
event_src.category = "Backup server"
id = "PT_Astra_RuBackup_syslog_603_Pool_group_deleted"
"""


def test_batch_yaml_contains_only_successful_rules(formula_factory):
    broken = formula_factory("artifact-broken", "parser.a", 4, "")
    good = formula_factory("artifact-good", "parser.b", 7, GOOD_FORMULA)

    exported = convert_formulas([good, broken])
    document = yaml.safe_load(exported.yaml)

    assert document["appendix"] is None
    assert [rule["name"] for rule in document["rules"]] == ["parser.b"]
    assert document["rules"][0]["uuid"] == "artifact-good"
    assert exported.report.total == 2
    assert exported.report.succeeded == 1
    assert exported.report.failed == 1
    assert [item.parser_id for item in exported.report.items] == ["parser.a", "parser.b"]
    assert exported.report.items[0].status == "failure"
    assert "Не удалось скачать правило" in exported.report.items[0].error_message
    assert exported.report.items[1].status == "success"
    assert exported.report.items[1].error_message is None
    assert exported.report.converter_version == "0.2.0"
    assert len(exported.report.source_set_sha256) == 64


def test_current_rubackup_formula_converts(formula_factory):
    source = formula_factory("rubackup-artifact", "rubackup.603.pool_group_deleted", 1, RUBACKUP_FORMULA)

    exported = convert_formulas([source])
    document = yaml.safe_load(exported.yaml)

    assert exported.report.failed == 0
    assert len(document["rules"]) == 1
    body = document["rules"][0]["rule_info"]["body"]
    assert "mp_csv" in body
    assert '"src_ip" = mp_ipaddr' in body
    assert '"time" = mp_datetime' in body


def test_appendix_parser_id_fails_without_changing_shared_appendix(formula_factory):
    reserved = formula_factory("artifact-reserved", "appendix.xp", 1, GOOD_FORMULA)
    good = formula_factory("artifact-good", "parser.good", 1, ANOTHER_GOOD_FORMULA)

    exported = convert_formulas([reserved, good])
    document = yaml.safe_load(exported.yaml)

    assert document["appendix"] is None
    assert [rule["name"] for rule in document["rules"]] == ["parser.good"]
    by_parser = {item.parser_id: item for item in exported.report.items}
    assert by_parser["appendix.xp"].status == "failure"
    assert "appendix.xp" in by_parser["appendix.xp"].error_message
    assert by_parser["parser.good"].status == "success"
    assert exported.report.total == 2
    assert exported.report.succeeded == 1
    assert exported.report.failed == 1


def test_empty_source_produces_valid_empty_yaml():
    exported = convert_formulas([])

    assert yaml.safe_load(exported.yaml) == {"appendix": None, "rules": []}
    assert exported.report.total == 0
    assert exported.report.succeeded == 0
    assert exported.report.failed == 0
    assert exported.report.items == []


def test_source_order_does_not_change_export(formula_factory):
    first = formula_factory("artifact-1", "parser.a", 1, GOOD_FORMULA)
    second = formula_factory("artifact-2", "parser.b", 2, ANOTHER_GOOD_FORMULA)

    forward = convert_formulas([first, second])
    reverse = convert_formulas([second, first])

    assert forward == reverse


def test_taxonomy_reference_is_part_of_source_and_report_identity(formula_factory):
    legacy = formula_factory("artifact-1", "parser.a", 1, GOOD_FORMULA)
    modern = legacy.model_copy(update={"taxonomy": "mp_siem_28.0"})

    legacy_export = convert_formulas([legacy])
    modern_export = convert_formulas([modern])

    assert legacy_export.report.source_set_sha256 != modern_export.report.source_set_sha256
    assert legacy_export.report.items[0].taxonomy == "mp_siem_8.0"
    assert modern_export.report.items[0].taxonomy == "mp_siem_28.0"


def test_formula_identity_is_checked_before_conversion(formula_factory):
    source = formula_factory("artifact-1", "parser.a", 1, GOOD_FORMULA)
    mismatched = source.model_copy(update={"formula_sha256": "0" * 64})

    with pytest.raises(ValueError, match="formula hash"):
        convert_formulas([mismatched])
