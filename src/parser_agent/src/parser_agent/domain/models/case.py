"""Форма наблюдения (Case): итоговый результат собирается слотами, а не диктуется.

`ObservationCase` — живой объект наблюдения: система знает форму с начала прогона,
инструменты заполняют слоты (`CaseForm`), `decision`/`parser_id` не объявлены в
форме — их выводит код на `submit` (см. agent/DESIGN_case-form.md).
"""
from typing import Literal

from pydantic import Field, model_validator

from .primitives import RegistryModel
from .research import ParserResponse, ResearchReport


class CaseForm(RegistryModel):
    """Заполняемая часть формы наблюдения: только то, что знает модель."""

    draft_id: str | None = Field(default=None, description="Черновик, привязанный к наблюдению")
    log_description: str | None = Field(default=None, description="Описание наблюдаемой RAW: формат и признаки без догадок")
    reason: str | None = Field(default=None, description="Обоснование вердикта")
    report: ResearchReport | None = Field(default=None, description="Отчёт исследования (обязателен при extend/new_branch)")
    submitted_response: ParserResponse | None = Field(default=None, description="Собранный submit-ом ответ; None до submission")


class ObservationCase(RegistryModel):
    """Наблюдение за одной RAW: форма + позиционные данные прогона."""

    case_id: str = Field(min_length=1, description="Стабильный идентификатор случая")
    raw: str = Field(min_length=1, description="Наблюдаемая строка (не изменяется)")
    base_release: int = Field(ge=0, description="Release, с которого началось наблюдение (база для verdict-деривации)")
    status: Literal["open", "submitted"] = Field(default="open", description="Фаза формы: заполняется / собрана submit-ом")
    research_id: int | None = Field(default=None, description="Сохранённое исследование после submit")
    form: CaseForm = Field(default_factory=CaseForm, description="Заполненные слоты")

    @model_validator(mode="after")
    def check_submission_shape(self):
        if self.status == "submitted" and self.form.submitted_response is None:
            raise ValueError("submitted case requires response")
        if self.status != "submitted" and self.form.submitted_response is not None:
            raise ValueError("response requires submitted status")
        return self
