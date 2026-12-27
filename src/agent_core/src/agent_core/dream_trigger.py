"""Механика триггера «сна»: когда dream созрел — по времени или по объёму входа.

Здесь только арифметика «накопилось ли с последнего сна»; что такое сон,
какие у него фазы и что считать входом — семантика потребителя. Инвариант
сна у потребителей двухфазный: (1) компактификация ядра реестра,
(2) отработка почты (обработка входящих требований/фидбеков).

Коды отказа: dream_trigger_config_positive (пороги должны быть >= 1),
dream_trigger_clock_must_be_aware (все времена — только timezoned).
"""

from datetime import datetime
from typing import TypedDict

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DreamVerdict(TypedDict):
    """Stable scheduler outcome with no hidden fallback state."""

    due: bool
    reason: str
    age_seconds: int | None
    inputs_since_last_run: int


def _check_aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError("dream_trigger_clock_must_be_aware")
    return value


class DreamTrigger(BaseModel):
    """Пороги зрелости сна: сработать, если с последнего сна прошло `max_age_seconds`
    либо обработано не меньше `min_new_inputs` единиц входа."""

    model_config = ConfigDict(extra="forbid")

    max_age_seconds: int = Field(description="Максимальный возраст последнего сна, после которого сон обязан (>= 1).")
    min_new_inputs: int = Field(description="Сколько новых единиц входа достаточно для сна раньше срока (>= 1).")

    @field_validator("max_age_seconds", "min_new_inputs")
    @classmethod
    def _check_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("dream_trigger_config_positive")
        return value

    def due(self, *, last_run_at: datetime | None, inputs_since_last_run: int, now: datetime) -> DreamVerdict:
        """Честный вердикт {due, reason}: never_run | age | volume | '' (не созрел)."""
        _check_aware(now)
        if last_run_at is not None:
            _check_aware(last_run_at)
        base: DreamVerdict = {"due": False, "reason": "", "age_seconds": None, "inputs_since_last_run": inputs_since_last_run}
        if last_run_at is None:
            return {**base, "due": True, "reason": "never_run"}
        age_seconds = max(0, int((now - last_run_at).total_seconds()))
        base["age_seconds"] = age_seconds
        if age_seconds >= self.max_age_seconds:
            return {**base, "due": True, "reason": "age"}
        if inputs_since_last_run >= self.min_new_inputs:
            return {**base, "due": True, "reason": "volume"}
        return base
