from typing import Literal

from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import PARSER_ID, RegistryModel


class NormalizationResponse(RegistryModel):
    decision: Literal["reuse", "extend", "new_profile", "blocked"]
    parser_id: str = Field(pattern=PARSER_ID.pattern)
    reason: str = Field(min_length=1)
    state_hash: str = ""
    limitations: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_completion(self):
        if self.decision == "blocked":
            if not self.limitations:
                raise ValueError("blocked response requires limitations")
        elif not self.state_hash:
            raise ValueError("accepted response requires validate_draft state_hash")
        return self
