"""Форма наблюдения (Case): итоговый результат собирается слотами, а не диктуется.

`ObservationCase` — живой объект наблюдения: система знает форму с начала прогона,
инструменты заполняют слоты (`CaseForm`), `decision`/`parser_id` не объявлены в
форме — их выводит код на `submit` (см. agent/DESIGN_case-form.md).
"""
from typing import Literal

from pydantic import Field, model_validator

from .primitives import RegistryModel
from ..mp.response import MpParserResponse
from .research import ParserResponse, ResearchReport


class CaseForm(RegistryModel):
    """Слоты модели и системные ссылки на рабочий/опубликованный результат."""

    draft_id: str | None = Field(default=None, description="Актуальный рабочий черновик наблюдения")
    published_draft_id: str | None = Field(default=None, description="Черновик, из которого опубликован результат")
    published_release: int | None = Field(default=None, ge=0, description="Active release, опубликованный из этого черновика")
    log_description: str | None = Field(default=None, description="Описание наблюдаемой RAW: формат и признаки без догадок")
    reason: str | None = Field(default=None, description="Обоснование вердикта")
    report: ResearchReport | None = Field(default=None, description="Отчёт исследования (обязателен при extend/new_branch)")
    mp_formula: str | None = Field(
        default=None,
        description="Optional formula.xp for official SDK validation; ordinary cases may also store it",
    )
    mp_profile: Literal["mp_siem_8.0", "mp_siem_28.0"] | None = Field(
        default=None,
        description="Controller-attached official taxonomy profile; legacy unscoped cases are not reusable",
    )
    mp_validated_formula_sha256: str | None = Field(
        default=None,
        description="SHA-256 of the exact formula that passed official compile and replay for this case",
    )
    mp_negative_evidence: list[str] = Field(
        default_factory=list,
        description="Exact RAW cases rejected during the successful official formula replay",
    )
    mp_parser_id: str | None = Field(default=None, description="XP-only parser identifier used for candidate scope")
    mp_family: str | None = Field(default=None, description="XP-only family used for candidate scope")
    submitted_response: ParserResponse | MpParserResponse | None = Field(
        default=None,
        description="Native ParserResponse or XP-only MpParserResponse assembled by submit",
    )


class ObservationCase(RegistryModel):
    """Наблюдение за одной RAW: форма + позиционные данные прогона."""

    case_id: str = Field(min_length=1, description="Стабильный идентификатор случая")
    raw: str = Field(min_length=1, description="Наблюдаемая строка (не изменяется)")
    base_release: int = Field(ge=0, description="Release, с которого началось наблюдение (база для verdict-деривации)")
    status: Literal["open", "submitted", "retired"] = Field(
        default="open",
        description="Фаза формы: заполняется / собрана submit-ом / отозвана retire-ем (исключена из кандидатов)",
    )
    research_id: int | None = Field(default=None, description="Сохранённое исследование после submit")
    form: CaseForm = Field(default_factory=CaseForm, description="Заполненные слоты")

    @model_validator(mode="after")
    def check_submission_shape(self):
        if self.status == "submitted" and self.form.submitted_response is None:
            raise ValueError("submitted case requires response")
        if self.status not in ("submitted", "retired") and self.form.submitted_response is not None:
            raise ValueError("response requires submitted status")
        return self
