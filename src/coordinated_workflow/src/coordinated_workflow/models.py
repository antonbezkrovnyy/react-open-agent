"""Public input and result models for coordinated rule authoring."""

from pydantic import BaseModel, ConfigDict, Field


class CoordinatedRequest(BaseModel):
    """One explicitly identified observation and its complete semantic evidence corpus."""

    model_config = ConfigDict(extra="forbid")

    rule_id: str = Field(min_length=1, description="Active parser/rule identifier shared by all three agents")
    case_id: str = Field(min_length=1, description="Explicit EvidenceCorpus case selected for the agent observations")
    raw: str = Field(min_length=1, description="RAW observation; must exactly match the selected evidence case")
    context: dict = Field(default_factory=dict, description="Optional observation context overrides such as reference_time")
    mp_formula: str | None = Field(
        default=None,
        description="Optional existing formula.xp candidate that every agent must validate rather than author blindly",
    )
    evidence: dict = Field(description="Complete JSON-compatible EvidenceCorpus, including positive and negative cases")
