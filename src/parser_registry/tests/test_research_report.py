import pytest

from parser_registry.engine import build_snapshot, dispatch, execute_parser, validate_snapshot
from parser_registry.domain import (
    Atom,
    Composite,
    EvidenceCase,
    FieldSpec,
    FormatFeature,
    Literal,
    ParserDefinition,
    ParserResponse,
    Pitfall,
    ResearchReport,
    StructureNode,
    Uncertainty,    make_layer,
)


def valid_report():
    return ResearchReport(
        essence="Наблюдаемая запись сообщает действие ACL для конкретного сообщения",
        structure=[
            StructureNode(path="$", format="Одна RAW строка", confidence="observed"),
            StructureNode(path="$.msg_id", format="Шестизначный message ID", confidence="observed"),
            StructureNode(path="$.action", format="Действие denied или permitted", confidence="observed"),
        ],
        strategy=["Использовать msg_id как stable dispatch key", "Не выводить action из msg_id"],
        record_schema=[
            FieldSpec(
                name="msg_id",
                source="$.msg_id",
                category="static",
                value="106100",
                description="Stable message identifier",
                confidence="observed",
            ),
            FieldSpec(
                name="action",
                source="$.action",
                category="dynamic",
                description="Observed action value",
                confidence="observed",
            ),
        ],
        format_features=[FormatFeature(
            property="Message ID присутствует в теге",
            implication="Message ID можно использовать для dispatch",
            confidence="observed",
        )],
        pitfalls=[Pitfall(
            name="Путаница severity и message ID",
            mechanism="Оба значения являются числами в одном теге",
            remediation="Хранить severity и msg_id как независимые captures",
        )],
        uncertainties=[Uncertainty(
            field="packet_hash",
            claim="Назначение hex-значения не установлено",
            confidence="unknown",
            required_context="Официальная документация источника",
        )],
    )


def test_research_report_has_no_executable_parser_or_decision():
    report = valid_report()
    assert report.record_schema[0].role == "terminal"
    assert report.record_schema[0].confidence == "observed"
    assert not hasattr(report, "parser")
    assert not hasattr(report, "decision")
    with pytest.raises(ValueError):
        ResearchReport.model_validate({
            **report.model_dump(mode="json"),
            "parser": {"patterns": {}},
        })


def test_research_report_enforces_cross_block_rules():
    report = valid_report()
    with pytest.raises(ValueError, match="contract_source_mismatch"):
        ResearchReport.model_validate({
            **report.model_dump(mode="json"),
            "record_schema": [
                report.record_schema[0].model_copy(update={"source": "$.missing"}),
                report.record_schema[1],
            ],
        })
    with pytest.raises(ValueError, match="raw must be dynamic and required"):
        ResearchReport.model_validate({
            **report.model_dump(mode="json"),
            "record_schema": [FieldSpec(
                name="raw",
                source="$",
                category="static",
                description="Invalid raw classification",
            )],
        })
    with pytest.raises(ValueError, match="dispatch message id must be required"):
        ResearchReport.model_validate({
            **report.model_dump(mode="json"),
            "record_schema": [
                report.record_schema[0].model_copy(update={"required": False}),
                report.record_schema[1],
            ],
        })


def test_research_report_is_stored_separately_from_response(postgres_registry):
    report = valid_report()
    response = ParserResponse(
        decision="new_branch",
        parser_id="test.action",
        log_description="Observed test record",
        reason="Validated research",
        research_report=report,
    )
    saved = postgres_registry.save_research(response)
    stored = postgres_registry.get_research(saved["id"])
    assert stored["response"].research_report is None
    assert stored["response"].parser_id == "test.action"
    assert stored["report"].model_dump(mode="json") == report.model_dump(mode="json")


def conditional_snapshot():
    return build_snapshot(
        literals=[
            Literal(
                name="PROTOCOL",
                values=["tcp", "udp", "icmp"],
                description="Observed protocol values",
                negative_examples=["unknown"],
            ),
            Literal(name="SPACE", values=[" "], description="One space", negative_examples=["\t"]),
        ],
        composites=[Composite(
            name="PROTOCOL_ENTRY",
            syntax="tree",
            pattern="%{PROTOCOL:protocol}(?:%{SPACE}%{PORT:src_port})?",
            description="Protocol with optional port",
            positive_examples=["tcp 22", "icmp"],
            negative_examples=["unknown"],
        )],
        atoms=[Atom(
            name="PORT",
            pattern=r"[0-9]{1,5}",
            description="Decimal port token",
            positive_examples=["0", "22"],
            negative_examples=["x"],
        )],
        parsers=[ParserDefinition(
            parser_id="test.conditional",
            family="test",
            layers=[make_layer(id="root", composite="PROTOCOL_ENTRY")],
            required_fields=["protocol"],
            record_schema=[
                FieldSpec(name="protocol", source="$.protocol", description="Observed protocol"),
                FieldSpec(
                    name="src_port",
                    source="$.src_port",
                    required=False,
                    type="integer",
                    description="Port only for TCP or UDP",
                    allowed_when={"protocol": ["tcp", "udp"]},
                    required_when={"protocol": ["tcp", "udp"]},
                ),
            ],
            evidence=[
                EvidenceCase(raw="tcp 22", expected={"protocol": "tcp", "src_port": "22"}),
                EvidenceCase(raw="tcp 0", expected={"protocol": "tcp", "src_port": "0"}),
                EvidenceCase(raw="icmp", expected={"protocol": "icmp"}),
            ],
            negative_evidence=["icmp 3", "tcp", "udp"],
            description="Conditional port contract",
        )],
        family_descriptions={"test": "Conditional research tests"},
    )


def test_conditional_required_types_and_zero_values_execute():
    snapshot = conditional_snapshot()
    assert validate_snapshot(snapshot)["ok"] is True
    parser = snapshot.parsers[0]
    assert execute_parser(snapshot, parser, "tcp 0")["ok"] is True
    assert execute_parser(snapshot, parser, "icmp")["ok"] is True
    assert execute_parser(snapshot, parser, "icmp 3")["error"] == "forbidden_field:src_port"
    assert execute_parser(snapshot, parser, "tcp")["error"] == "missing_conditional_field:src_port"
    assert dispatch(snapshot, "udp")["status"] == "unknown"


def test_change_response_requires_report_and_matching_executable_schema(postgres_registry):
    from parser_registry.agent.validation import check_response

    missing = ParserResponse(
        decision="new_branch",
        parser_id="test.conditional",
        log_description="Observed conditional record",
        reason="Missing research",
    )
    assert check_response(missing, "icmp")["error"] == "missing_research_report"

    snapshot = conditional_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["ok"] is True
    response = ParserResponse(
        decision="extend",
        parser_id="test.conditional",
        log_description="Observed conditional record",
        reason="Mismatched research schema",
        research_report=valid_report(),
    )
    assert check_response(response, "icmp")["error"] == "research_schema_mismatch"


def test_field_type_is_checked_at_execution():
    snapshot = conditional_snapshot()
    parser = snapshot.parsers[0]
    invalid = parser.model_copy(update={
        "record_schema": [
            parser.record_schema[0].model_copy(update={"type": "integer"}),
            parser.record_schema[1],
        ],
    })
    result = execute_parser(snapshot, invalid, "icmp")
    assert result["ok"] is False
    assert result["error"] == "invalid_field_type:protocol:expected=integer"
