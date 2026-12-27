"""MP-specific Parser response contracts."""

import re
from typing import Literal as TypingLiteral

from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import PARSER_ID, RegistryModel


MP_XP_FAMILY = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z0-9_]+)*$")


class MpParserResponse(RegistryModel):
    """Result of the separate XP-only Parser workflow, never a Native Registry verdict."""

    decision: TypingLiteral["reuse", "new_formula", "unknown"] = Field(
        description="Whether official replay reused an existing formula, accepted a new one, or stayed unknown",
    )
    parser_id: str | None = Field(default=None, description="XP parser identifier required for an accepted formula")
    family: str | None = Field(default=None, description="XP parser family used for scoped candidate reuse")
    log_description: str = Field(default="", description="Observed RAW format description without guessed semantics")
    reason: str = Field(min_length=1, description="Evidence-based explanation of the XP outcome")
    formula_sha256: str | None = Field(
        default=None,
        min_length=64,
        max_length=64,
        description="SHA-256 of the exact accepted formula.xp; absent for unknown",
    )

    @model_validator(mode="after")
    def check_decision(self):
        if self.decision == "unknown":
            if self.parser_id is not None or self.family is not None or self.formula_sha256 is not None:
                raise ValueError("unknown_mp_response_with_formula")
            return self
        if not self.parser_id or not self.family or not self.formula_sha256:
            raise ValueError("accepted_mp_response_incomplete")
        if not PARSER_ID.fullmatch(self.parser_id) or not MP_XP_FAMILY.fullmatch(self.family):
            raise ValueError("parser_id_family_mismatch")
        if self.parser_id != self.family and not self.parser_id.startswith((f"{self.family}.", f"{self.family}_")):
            raise ValueError("parser_id_family_mismatch")
        return self
