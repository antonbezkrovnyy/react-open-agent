"""Форма наблюдения (Case): итоговый результат собирается слотами, а не диктуется.

`ObservationCase` — живой объект наблюдения: система знает форму с начала прогона,
инструменты заполняют слоты (`CaseForm`), `decision`/`parser_id` не объявлены в
форме — их выводит код на `submit` (см. agent/DESIGN_case-form.md).
"""
from typing import Literal

from pydantic import Field, model_validator

from .coordinated import CoordinatedExtractionPayload
from .primitives import RegistryModel
from .research import ParserResponse, ResearchReport


class CaseForm(RegistryModel):
    """Слоты модели и системные ссылки на рабочий/опубликованный результат."""

    draft_id: str | None = Field(default=None, description="Актуальный рабочий черновик наблюдения")
    published_draft_id: str | None = Field(default=None, description="Черновик, из которого опубликован результат")
    published_release: int | None = Field(default=None, ge=0, description="Active release, опубликованный из этого черновика")
    log_description: str | None = Field(default=None, description="Описание наблюдаемой RAW: формат и признаки без догадок")
    reason: str | None = Field(default=None, description="Обоснование вердикта")
    report: ResearchReport | None = Field(default=None, description="Отчёт исследования (обязателен при extend/new_branch)")
    coordinated: bool = Field(default=False, description="Наблюдение участвует в coordinated extraction onboarding/reuse")
    coordinated_extraction: CoordinatedExtractionPayload | None = Field(
        default=None,
        description="Package-local probe-envelope + CEF payload; обязателен к submit при coordinated=true",
    )
    mp_formula: str | None = Field(
        default=None,
        description="Optional formula.xp for official SDK validation; coordinated submit requires it, ordinary cases may also store it",
    )
    submitted_response: ParserResponse | None = Field(default=None, description="Собранный submit-ом ответ; None до submission")

    @model_validator(mode="after")
    def check_coordinated_payload(self):
        if self.coordinated_extraction is not None and not self.coordinated:
            raise ValueError("coordinated_payload_requires_coordinated")
        return self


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
