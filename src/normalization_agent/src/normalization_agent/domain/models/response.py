from typing import Literal

from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import PARSER_ID, RegistryModel


class NormalizationResponse(RegistryModel):
    """Финальный ответ нормализатора: доменный вердикт с доказательством валидации."""

    decision: Literal["reuse", "extend", "new_profile", "blocked"] = Field(
        description="Доменный вердикт: reuse|extend|new_profile|blocked")
    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Scoped parser_id задания")
    reason: str = Field(min_length=1, description="Краткое обоснование вердикта по-английски")
    unused_capture_reasons: dict[str, str] = Field(default_factory=dict, description="Причина оставления capture unused: имя_capture -> объяснение по-английски")
    state_hash: str = Field(default="", description="state_hash последнего успешного validate_draft; обязателен для принятых решений")
    limitations: list[str] = Field(default_factory=list, description="Конкретные ограничения; обязательны для blocked")

    @model_validator(mode="after")
    def check_completion(self):
        if self.decision == "blocked":
            if not self.limitations:
                raise ValueError("blocked response requires limitations")
        elif not self.state_hash:
            raise ValueError("accepted response requires validate_draft state_hash")
        return self
