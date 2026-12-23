from parser_agent.services.feedback import capability_problem


def test_feedback_preserves_agent_free_category_contract_and_filters(postgres_registry):
    parser = postgres_registry.report_feedback(
        "narrow_execution_context",
        "Нужен scoped parser context",
        ["raw-parser"],
        agent="parser",
        proposed_contract="inspect_one(parser_id)",
        details={"parser_id": "test.auth"},
    )
    normalization = capability_problem(
        "developer_owned_transform",
        "Нужен новый Transform",
        "normalize timestamp",
        tool_name="upsert_transform",
        proposed_contract="Добавить pure implementation с tests",
        evidence=["raw-normalization"],
    )
    assert parser["agent"] == "parser"
    assert normalization["agent"] == "normalization"
    assert parser["id"] != normalization["id"]

    repeated = postgres_registry.report_feedback(
        "narrow_execution_context",
        "Нужен scoped parser context",
        ["raw-parser-2"],
        agent="parser",
    )
    assert repeated["id"] == parser["id"]

    parser_items = postgres_registry.list_feedback(None, agent="parser", query="scoped")
    assert len(parser_items) == 1
    assert parser_items[0]["occurrences"] == 2
    assert parser_items[0]["proposed_contract"] == "inspect_one(parser_id)"
    assert parser_items[0]["details"]["parser_id"] == "test.auth"
    assert set(parser_items[0]["evidence"]) == {"raw-parser", "raw-parser-2"}

    normalization_items = postgres_registry.list_feedback(None, agent="normalization", category="developer_owned_transform")
    assert len(normalization_items) == 1
    assert normalization_items[0]["details"]["source"] == "normalization"
    assert "pure implementation" in normalization_items[0]["proposed_contract"]



