"""Exchange-сервис парсера: кросс-агентский ящик поверх agent_core.exchange.

Сервис не знает домена требований — только конверт. Конкретные отправители
(например, нормализатор) строят ExchangeRequest с нужным payload и зовут
`send_request`; закрытие требований — `send_response` / `resolve_request`.
"""

from agent_core.exchange import ExchangeRequest, ExchangeResponse

from parser_agent.storage import exchange as exchange_repository
from parser_agent.storage.db import session_scope


def send_request(
    sender: str,
    recipient: str,
    subject: str,
    *,
    payload: dict | None = None,
    blocking: bool = False,
    evidence: list[str] | None = None,
    proposed_contract: str = "",
) -> dict:
    request = ExchangeRequest(
        sender=sender,
        recipient=recipient,
        subject=subject,
        payload=payload or {},
        blocking=blocking,
        evidence=evidence or [],
        proposed_contract=proposed_contract,
    )
    with session_scope() as session:
        return exchange_repository.save_request(session, request)


def send_response(
    sender: str,
    recipient: str,
    request_id: str,
    ok: bool,
    resolution: str,
) -> dict:
    response = ExchangeResponse(
        sender=sender,
        recipient=recipient,
        request_id=request_id,
        ok=ok,
        resolution=resolution,
    )
    with session_scope() as session:
        return exchange_repository.save_response(session, response)


def list_messages(
    *,
    status: str | None = "open",
    recipient: str = "",
    sender: str = "",
    kind: str = "",
) -> list[dict]:
    with session_scope() as session:
        return exchange_repository.list_messages(
            session,
            status=status,
            recipient=recipient,
            sender=sender,
            kind=kind,
        )


def resolve_request(signature: str, resolution: str) -> dict:
    with session_scope() as session:
        return exchange_repository.resolve_request(session, signature, resolution)


def normalization_to_parser(
    category: str,
    parser_id: str,
    summary: str,
    evidence: list[str],
    proposed_contract: str,
    blocking: bool = False,
    details: dict | None = None,
) -> dict:
    """Совместимый мост: старый feedback-API теперь порождает ExchangeRequest.

    Возвращает id exchange-сообщения, signature и blocking — web и тесты могут
    читать ящик через `list_messages(recipient="parser")`.
    """
    payload = {"parser_id": parser_id, "category": category, **(details or {})}
    return send_request(
        sender="normalization",
        recipient="parser",
        subject=summary,
        payload=payload,
        blocking=blocking,
        evidence=evidence,
        proposed_contract=proposed_contract,
    )
