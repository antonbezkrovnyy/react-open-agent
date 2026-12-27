"""Контракт обмена требованиями между агентами (добавлен как общий механизм).

Здесь только механика пересылки: кто кому шлёт требование и чем закрывает
чужое требование. Семантика — каталог категорий, статус-машины, вердикты —
остаётся у потребителей: `payload` открыт, участники — произвольные
snake_case-имена (закрытого списка агентов в ядре нет сознательно, иначе
каждый новый агент ломал бы ядро).

Коды отказа (ValueError строкой; потребитель вносит нужный в свой
ERROR_CATALOG при adoption):
    exchange_sender_recipient_must_differ — конверт адресован самому себе;
    exchange_created_at_must_be_aware     — время без таймзоны;
    exchange_subject_required             — subject пуст после strip;
    exchange_request_id_required          — ответ без ссылки на требование.
"""

import hashlib
import json
from datetime import datetime, timezone
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationInfo, field_validator, model_validator

_SNAKE = r"^[a-z][a-z0-9]*(_[a-z0-9]+)*$"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _canonical_sha256(parts: dict[str, object]) -> str:
    text = json.dumps(parts, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class _ExchangeEnvelope(BaseModel):
    """Общая форма конверта: разный адресант/адресат, timezoned-время, extra запрещён."""

    model_config = ConfigDict(extra="forbid")

    sender: str = Field(pattern=_SNAKE, description="Имя агента-отправителя (snake_case; реестр имён — вне ядра).")
    recipient: str = Field(pattern=_SNAKE, description="Имя агента-получателя (snake_case).")
    created_at: datetime = Field(default_factory=_utcnow, description="Момент отправления; только timezoned (UTC по умолчанию).")

    @model_validator(mode="after")
    def _check_not_self_addressed(self) -> "_ExchangeEnvelope":
        if self.sender == self.recipient:
            raise ValueError("exchange_sender_recipient_must_differ")
        return self

    @field_validator("created_at")
    @classmethod
    def _check_aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
            raise ValueError("exchange_created_at_must_be_aware")
        return value

    def _signature_parts(self) -> dict[str, object]:
        raise NotImplementedError

    def signature(self) -> str:
        """Идемпотентный отпечаток сообщения: стабилен между повторными отправками
        (created_at в него НЕ входит) — storage может дедупить по нему, как feedback."""
        return _canonical_sha256(self._signature_parts())


class ExchangeRequest(_ExchangeEnvelope):
    """Требование одного агента к другому (например, mapper → normalization: нужно поле)."""

    kind: Literal["request"] = Field(default="request", description="Дискриминатор конверта: требование.")
    subject: str = Field(min_length=1, description="Чего хочет отправитель и зачем — одна строка, смысл вне ядра не интерпретируется.")
    payload: dict[str, object] = Field(default_factory=dict, description="Доменное содержание требования — полностью зона потребителей.")
    blocking: bool = Field(default=False, description="True: без закрытия требования работа отправителя встаёт.")
    evidence: list[str] = Field(default_factory=list, description="Доказательства требования: RAW, id записей, пути трасс.")
    proposed_contract: str = Field(default="", description="Формулировка желаемого контракта, если отправитель её умеет.")

    @field_validator("subject")
    @classmethod
    def _check_subject(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("exchange_subject_required")
        return value.strip()

    def _signature_parts(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "sender": self.sender,
            "recipient": self.recipient,
            "subject": self.subject,
            "payload": self.payload,
        }


class ExchangeResponse(_ExchangeEnvelope):
    """Закрытие чужого требования: что сделано или почему отказ."""

    kind: Literal["response"] = Field(default="response", description="Дискриминатор конверта: ответ на требование.")
    request_id: str = Field(min_length=1, description="signature() требования, на которое отвечает этот конверт.")
    ok: bool = Field(description="True — требование принято/исполнено; False — отказ с обоснованием.")
    resolution: str = Field(min_length=1, description="Отчёт адресату: что именно сделано или почему невозможно.")

    @field_validator("request_id", "resolution")
    @classmethod
    def _check_not_blank(cls, value: str, info: ValidationInfo) -> str:
        if not value.strip():
            raise ValueError("exchange_request_id_required" if info.field_name == "request_id" else "exchange_resolution_required")
        return value.strip()

    def _signature_parts(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "request_id": self.request_id,
            "sender": self.sender,
            "recipient": self.recipient,
        }


ExchangeMessage = Annotated[Union[ExchangeRequest, ExchangeResponse], Field(discriminator="kind")]

EXCHANGE_MESSAGE_ADAPTER: TypeAdapter[Union[ExchangeRequest, ExchangeResponse]] = TypeAdapter(ExchangeMessage)
