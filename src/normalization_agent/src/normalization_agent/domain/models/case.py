"""Форма наблюдения (Case): нормализованная запись собирается слотами, вердикт выводит код.

`ObservationCase` — живой объект наблюдения: система знает форму с начала прогона,
инструменты заполняют слоты (`CaseForm`), `verdict` в форме не объявлен — его
выводит деривация по фактам (active release vs base_release vs черновик).
Вердикты доменные: reuse / extend / new_profile / blocked.
"""
from typing import Literal

from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import PARSER_ID, RegistryModel

from .coordinated import CoordinatedTransformationPayload
from .registry import NormalizationContext


Verdict = Literal["reuse", "extend", "new_profile", "blocked"]


class FieldMetadata(RegistryModel):
    """Метаданные normalized-поля для taxonomy agent."""

    type: str = Field(description="Тип normalized-поля")
    description: str = Field(description="Описание поля")
    description_en: str = Field(default="", description="Английский исходник описания")


class CaseResult(RegistryModel):
    """Собранный submit-ом итог наблюдения: вердикт выведен кодом, не моделью."""

    verdict: Verdict = Field(description="Доменный вердикт, выведенный деривацией по фактам")
    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Scoped parser_id наблюдения")
    normalization_release: int = Field(ge=0, description="Release, к которому относится итог")
    draft_id: str | None = Field(default=None, description="Черновик, из которого собран итог")
    normalized: dict[str, object] = Field(default_factory=dict, description="Детерминированный прогон профиля")
    field_metadata: dict[str, FieldMetadata] = Field(default_factory=dict, description="Метаданные normalized-полей для taxonomy agent")
    unused_capture_reasons: dict[str, str] = Field(default_factory=dict, description="Объяснение для каждого unused capture от модели")
    blocking_feedback_ids: list[int] = Field(default_factory=list, description="Открытые blocking feedback при blocked")


class CaseForm(RegistryModel):
    """Заполняемая часть формы наблюдения: только то, что знает модель."""

    draft_id: str | None = Field(default=None, description="Черновик, привязанный к наблюдению")
    reason: str | None = Field(default=None, description="Обоснование вердикта")
    limitations: str | None = Field(default=None, description="Ограничения и недоказанные смыслы")
    unused_capture_reasons: dict[str, str] | None = Field(default=None, description="Объяснение для каждого unused capture")
    coordinated: bool = Field(default=False, description="Whether this is a coordinated onboarding/reuse observation")
    coordinated_payload: CoordinatedTransformationPayload | None = Field(
        default=None,
        description="Closed coordinated operations in canonical JSON shape; required before coordinated submit",
    )
    mp_formula: str | None = Field(
        default=None,
        description="Optional formula.xp for official SDK validation; coordinated submit requires it, ordinary cases may also store it",
    )
    submitted_result: CaseResult | None = Field(default=None, description="Собранный submit-ом итог; None до submission")

    @model_validator(mode="after")
    def check_coordinated_payload(self):
        if not self.coordinated and self.coordinated_payload is not None:
            raise ValueError("coordinated_payload_forbidden")
        return self


class ObservationCase(RegistryModel):
    """Наблюдение за одной строкой parser: форма + позиционные данные прогона."""

    case_id: str = Field(min_length=1, description="Стабильный идентификатор случая")
    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Целевой parser наблюдения")
    raw: str = Field(min_length=1, description="Наблюдаемая строка (не изменяется)")
    context: NormalizationContext = Field(default_factory=NormalizationContext, description="Контекст прогона (reference_time, timezone)")
    base_release: int = Field(ge=0, description="Normalization release, с которого началось наблюдение (база деривации)")
    parser_release: int = Field(ge=0, description="Parser release наблюдения (профиль привязан к нему)")
    status: Literal["open", "submitted", "stale"] = Field(default="open", description="Фаза формы: заполняется / собрана submit-ом / закрыта GC")
    research_id: int | None = Field(default=None, description="Сохранённое исследование после submit")
    form: CaseForm = Field(default_factory=CaseForm, description="Заполненные слоты")

    @model_validator(mode="after")
    def check_submission_shape(self):
        if self.status == "submitted" and self.form.submitted_result is None:
            raise ValueError("submitted case requires result")
        if self.status != "submitted" and self.form.submitted_result is not None:
            raise ValueError("result requires submitted status")
        return self
