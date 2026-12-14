"""Персистентность exchange-сообщений (agent_core.exchange) в парсере."""
from agent_core.exchange import ExchangeRequest, ExchangeResponse
from parser_agent.services import exchange as exchange_service


def test_send_request_stores_open_message(postgres_registry):
    result = exchange_service.send_request(
        sender="normalization",
        recipient="parser",
        subject="Need field X",
        payload={"parser_id": "test.auth", "category": "missing_capture"},
        blocking=True,
        evidence=["raw-1"],
        proposed_contract="Add capture X",
    )
    assert result["ok"] is True
    assert result["signature"]
    assert result["blocking"] is True

    messages = postgres_registry.list_exchange_messages(status="open", recipient="parser")
    item = next(m for m in messages if m["id"] == result["id"])
    assert item["sender"] == "normalization"
    assert item["recipient"] == "parser"
    assert item["subject"] == "Need field X"
    assert item["payload"]["parser_id"] == "test.auth"
    assert item["evidence"] == ["raw-1"]
    assert item["proposed_contract"] == "Add capture X"


def test_send_request_deduplicates_by_signature(postgres_registry):
    result1 = exchange_service.send_request(
        sender="normalization",
        recipient="parser",
        subject="Same",
        payload={"a": 1},
    )
    result2 = exchange_service.send_request(
        sender="normalization",
        recipient="parser",
        subject="Same",
        payload={"a": 1},
    )
    assert result1["id"] == result2["id"]
    assert result1["signature"] == result2["signature"]


def test_send_response_closes_request(postgres_registry):
    request_result = exchange_service.send_request(
        sender="normalization",
        recipient="parser",
        subject="Need field Y",
        payload={"parser_id": "test.auth"},
    )
    signature = request_result["signature"]

    response_result = exchange_service.send_response(
        sender="parser",
        recipient="normalization",
        request_id=signature,
        ok=True,
        resolution="Implemented in release 42",
    )
    assert response_result["ok"] is True

    open_requests = postgres_registry.list_exchange_messages(status="open", recipient="parser")
    assert not any(m["signature"] == signature for m in open_requests)


def test_normalization_to_parser_bridge(postgres_registry):
    result = exchange_service.normalization_to_parser(
        category="missing_capture",
        parser_id="test.auth",
        summary="Normalized source_ip cannot be proven without capture",
        evidence=["normalized evidence"],
        proposed_contract="Добавить capture через parser draft и replay",
        details={"candidate_id": "NDREAM-001"},
    )
    assert result["signature"]
    messages = postgres_registry.list_exchange_messages(status="open", recipient="parser")
    item = next(m for m in messages if m["id"] == result["id"])
    assert item["payload"]["category"] == "missing_capture"
    assert item["payload"]["candidate_id"] == "NDREAM-001"


def test_exchange_signature_matches_agent_core_model(postgres_registry):
    result = exchange_service.send_request(
        sender="mapper",
        recipient="parser",
        subject="Map field",
        payload={"field": "src_ip"},
    )
    request = ExchangeRequest(
        sender="mapper",
        recipient="parser",
        subject="Map field",
        payload={"field": "src_ip"},
        evidence=[],
        proposed_contract="",
    )
    assert result["signature"] == request.signature()
