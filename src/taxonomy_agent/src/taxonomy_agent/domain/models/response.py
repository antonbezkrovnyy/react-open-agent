"""Structured final response returned by the taxonomy LLM loop."""

from typing import Literal

from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import PARSER_ID, RegistryModel


class TaxonomyResponse(RegistryModel):
    """Final taxonomy decision with proof of validation or explicit limitations."""

    decision: Literal["reuse", "extend", "new_mapping", "blocked"] = Field(
        description="Requested decision; accepted responses are checked against the code-derived case verdict",
    )
    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Exactly the scoped parser_id from the observation")
    reason: str = Field(min_length=1, description="Concise evidence-based explanation in English")
    state_hash: str = Field(default="", description="Exact state_hash returned by the latest successful validate_draft")
    limitations: list[str] = Field(default_factory=list, description="Concrete unresolved limitations; required when blocked")
    unused_normalized_reasons: dict[str, str] = Field(
        default_factory=dict,
        description="Reason for every normalized field intentionally not used as a mapping source",
    )

    @model_validator(mode="after")
    def check_completion(self) -> "TaxonomyResponse":
        if self.decision == "blocked":
            if not self.limitations:
                raise ValueError("blocked response requires limitations")
        elif not self.state_hash:
            raise ValueError("accepted response requires validate_draft state_hash")
        return self
