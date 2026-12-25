"""Контракт обмена требованиями: форма, инварианты конверта, идемпотентный отпечаток."""
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from agent_core.exchange import EXCHANGE_MESSAGE_ADAPTER, ExchangeRequest, ExchangeResponse

REQUEST_FIELDS = {
    "sender": "mapper",
    "recipient": "normalization",
    "subject": "Нужен абсолютный event_timestamp",
    "payload": {"field": "event_timestamp", "sources": ["month", "day", "time"]},
    "blocking": True,
    "evidence": ["solaris.sshd captures month/day/time"],
}


def make_request(**overrides) -> ExchangeRequest:
    return ExchangeRequest.model_validate({**REQUEST_FIELDS, **overrides})


def make_response(request: ExchangeRequest, **overrides) -> ExchangeResponse:
    base = {
        "sender": "normalization",
        "recipient": "mapper",
        "request_id": request.signature(),
        "ok": True,
        "resolution": "event_timestamp опубликован в релизе 2",
    }
    return ExchangeResponse.model_validate({**base, **overrides})


def test_request_roundtrip_and_defaults():
    request = make_request()
    assert request.kind == "request"
    assert request.created_at.tzinfo is not None
    assert request.proposed_contract == ""


def test_self_addressed_rejected():
    with pytest.raises(ValidationError, match="exchange_sender_recipient_must_differ"):
        make_request(recipient="mapper")


def test_blank_subject_rejected():
    with pytest.raises(ValidationError, match="exchange_subject_required"):
        make_request(subject="   ")


def test_naive_created_at_rejected():
    with pytest.raises(ValidationError, match="exchange_created_at_must_be_aware"):
        make_request(created_at=datetime(2026, 12, 12, 12, 0, 0))


def test_unknown_sender_name_pattern_rejected():
    with pytest.raises(ValidationError):
        make_request(sender="Mapper-Agent")


def test_extra_fields_forbidden():
    with pytest.raises(ValidationError):
        ExchangeRequest.model_validate({**REQUEST_FIELDS, "status": "open"})


def test_response_requires_request_id():
    with pytest.raises(ValidationError, match="exchange_request_id_required"):
        ExchangeResponse.model_validate({
            "kind": "response",
            "sender": "normalization",
            "recipient": "mapper",
            "request_id": " ",
            "ok": True,
            "resolution": "готово",
        })


def test_response_requires_nonempty_resolution():
    with pytest.raises(ValidationError, match="exchange_resolution_required"):
        ExchangeResponse.model_validate({
            "kind": "response",
            "sender": "normalization",
            "recipient": "mapper",
            "request_id": "request-1",
            "ok": True,
            "resolution": " ",
        })


def test_signature_is_idempotent_and_payload_sensitive():
    first = make_request()
    again = make_request(created_at=datetime(2030, 1, 1, tzinfo=timezone.utc))
    assert first.signature() == again.signature()
    changed = make_request(payload={**REQUEST_FIELDS["payload"], "field": "event_time"})
    assert changed.signature() != first.signature()


def test_response_signature_binds_request_only():
    request = make_request()
    response = make_response(request)
    other = make_response(request, resolution="отказ: неприменимо", ok=False)
    assert response.signature() == other.signature()
    assert response.signature() != request.signature()


def test_discriminator_adapter_parses_both_kinds():
    request = make_request()
    parsed = EXCHANGE_MESSAGE_ADAPTER.validate_python(request.model_dump(mode="json"))
    assert isinstance(parsed, ExchangeRequest)
    parsed_back = EXCHANGE_MESSAGE_ADAPTER.validate_python(make_response(request).model_dump(mode="json"))
    assert isinstance(parsed_back, ExchangeResponse)
    assert parsed_back.request_id == parsed.signature()
