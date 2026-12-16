"""Персистентность exchange-сообщений (agent_core.exchange) в схеме парсера.

Хранилище не интерпретирует payload — это зона потребителей; здесь только
конверт + статус. Дедуп по signature из agent_core.exchange (created_at в
подпись не входит, поэтому повторная отправка того же требования не плодит
записи, а обновляет существующую open).
"""
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from agent_core.exchange import ExchangeRequest, ExchangeResponse

from parser_agent.storage.db import utc_datetime
from parser_agent.storage.models import ExchangeMessageRecord


def _now():
    return utc_datetime()


def save_request(session: Session, request: ExchangeRequest) -> dict:
    signature = request.signature()
    now = _now()
    inserted = session.execute(pg_insert(ExchangeMessageRecord).values(
        signature=signature,
        kind="request",
        sender=request.sender,
        recipient=request.recipient,
        subject=request.subject,
        payload=request.payload,
        blocking=request.blocking,
        evidence=request.evidence,
        proposed_contract=request.proposed_contract,
        status="open",
        created_at=now,
    ).on_conflict_do_nothing(index_elements=[ExchangeMessageRecord.signature]).returning(ExchangeMessageRecord.id))
    record = session.scalar(select(ExchangeMessageRecord).where(
        ExchangeMessageRecord.signature == signature,
    ).with_for_update())
    if record is None:
        raise RuntimeError("exchange_upsert_lost")
    if inserted.scalar_one_or_none() is None:
        record.blocking = record.blocking or request.blocking
        record.proposed_contract = request.proposed_contract or record.proposed_contract
        record.evidence = list(dict.fromkeys([*record.evidence, *request.evidence]))
        record.payload = {**record.payload, **request.payload}
    session.flush()
    return {"ok": True, "id": record.id, "signature": signature, "blocking": record.blocking}


def save_response(session: Session, response: ExchangeResponse) -> dict:
    signature = response.signature()
    now = _now()
    session.execute(pg_insert(ExchangeMessageRecord).values(
        signature=signature,
        kind="response",
        sender=response.sender,
        recipient=response.recipient,
        subject="",
        payload={},
        blocking=False,
        evidence=[],
        request_id=response.request_id,
        ok=response.ok,
        resolution=response.resolution,
        proposed_contract="",
        status="resolved",
        created_at=now,
        resolved_at=now,
    ).on_conflict_do_nothing(index_elements=[ExchangeMessageRecord.signature]).returning(ExchangeMessageRecord.id))
    record = session.scalar(select(ExchangeMessageRecord).where(
        ExchangeMessageRecord.signature == signature,
    ).with_for_update())
    if record is None:
        raise RuntimeError("exchange_upsert_lost")
    record.ok = response.ok
    record.resolution = response.resolution
    record.resolved_at = now
    record.status = "resolved"
    # Закрываем исходный запрос, если он ещё открыт.
    request_record = session.scalar(select(ExchangeMessageRecord).where(
        ExchangeMessageRecord.signature == response.request_id,
        ExchangeMessageRecord.kind == "request",
    ).with_for_update())
    if request_record is not None and request_record.status == "open":
        request_record.status = "resolved"
        request_record.resolved_at = now
    session.flush()
    return {"ok": True, "id": record.id, "signature": signature}


def list_messages(
    session: Session,
    *,
    status: str | None = "open",
    recipient: str = "",
    sender: str = "",
    kind: str = "",
) -> list[dict]:
    statement = select(ExchangeMessageRecord).order_by(ExchangeMessageRecord.id.desc())
    if status is not None:
        statement = statement.where(ExchangeMessageRecord.status == status)
    if recipient:
        statement = statement.where(ExchangeMessageRecord.recipient == recipient)
    if sender:
        statement = statement.where(ExchangeMessageRecord.sender == sender)
    if kind:
        statement = statement.where(ExchangeMessageRecord.kind == kind)
    return [_serialize(record) for record in session.scalars(statement).all()]


def resolve_request(session: Session, signature: str, resolution: str) -> dict:
    record = session.scalar(select(ExchangeMessageRecord).where(
        ExchangeMessageRecord.signature == signature,
        ExchangeMessageRecord.kind == "request",
    ))
    if record is None:
        return {"ok": False, "error": "exchange_request_not_found"}
    if record.status == "resolved":
        return {"ok": True, "id": record.id, "signature": signature, "status": "unchanged"}
    record.status = "resolved"
    record.resolution = resolution
    record.resolved_at = _now()
    session.flush()
    return {"ok": True, "id": record.id, "signature": signature, "status": "resolved"}


def _serialize(record: ExchangeMessageRecord) -> dict:
    return {
        "id": record.id,
        "signature": record.signature,
        "kind": record.kind,
        "sender": record.sender,
        "recipient": record.recipient,
        "subject": record.subject,
        "payload": record.payload,
        "blocking": record.blocking,
        "evidence": record.evidence,
        "proposed_contract": record.proposed_contract,
        "request_id": record.request_id,
        "ok": record.ok,
        "resolution": record.resolution,
        "status": record.status,
        "created_at": record.created_at.isoformat() if record.created_at else None,
        "resolved_at": record.resolved_at.isoformat() if record.resolved_at else None,
    }
