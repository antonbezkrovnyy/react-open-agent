"""Хелпер сборки входа из фикстур EVENTLOG (OpenSpec add-eventlog-normalization, задача 2.3)."""

from eventlog_fixtures import load_eventlog_fixtures

DIR_4688 = "4688_A_new_process_has_been_created"
DIR_4698 = "4698_A_scheduled_task_was_created"
DIR_1644 = "1644_ldap_query"


def test_load_all_eventlog_fixtures() -> None:
    rules = load_eventlog_fixtures().rules

    assert [(rule.id, rule.name) for rule in rules] == [
        ("PT-NF-1841", f"Microsoft/Windows/eventlog/Common/Security/{DIR_4688}"),
        ("PT-NF-1844", f"Microsoft/Windows/eventlog/Common/Security/{DIR_4698}"),
        ("PT-NF-2110", f"Microsoft/Windows/eventlog/Server_Roles/AD/Directory_Service/{DIR_1644}"),
    ]
    for rule in rules:
        assert rule.formula is not None and rule.formula.startswith("EVENTLOG = ")


def test_load_selected_eventlog_fixtures_in_given_order() -> None:
    rules = load_eventlog_fixtures(DIR_4698, DIR_4688).rules

    assert [rule.id for rule in rules] == ["PT-NF-1844", "PT-NF-1841"]
