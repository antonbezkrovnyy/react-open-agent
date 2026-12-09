from sqlalchemy import DateTime, String, inspect, text

from parser_registry.storage.migrations import migrate


def test_parser_migrations_round_trip(postgres_registry):
    target = postgres_registry.engine()
    with target.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS alembic_version"))

    migrate(target)
    feedback_columns = {
        column["name"]: column["type"]
        for column in inspect(target).get_columns("parser_feedback")
    }
    assert isinstance(feedback_columns["created_at"], DateTime)
    assert feedback_columns["created_at"].timezone is True
    index_names = {index["name"] for index in inspect(target).get_indexes("parser_feedback")}
    assert "uq_parser_feedback_open_dedup" in index_names
    assert "parser_localized_descriptions" in inspect(target).get_table_names()
    research_columns = {column["name"] for column in inspect(target).get_columns("parser_research")}
    assert {"response_ru", "report_ru"}.issubset(research_columns)

    migrate(target, "0001")
    feedback_columns = {
        column["name"]: column["type"]
        for column in inspect(target).get_columns("parser_feedback")
    }
    assert isinstance(feedback_columns["created_at"], String)
    index_names = {index["name"] for index in inspect(target).get_indexes("parser_feedback")}
    assert "uq_parser_feedback_open_dedup" not in index_names

    migrate(target)
    feedback_columns = {
        column["name"]: column["type"]
        for column in inspect(target).get_columns("parser_feedback")
    }
    assert isinstance(feedback_columns["created_at"], DateTime)
    assert feedback_columns["created_at"].timezone is True
