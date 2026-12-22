"""Durable, content-identified MP SIEM XP artifacts and their release lineage."""

import hashlib

from parser_agent.domain.models.primitives import PARSER_ID, RegistryModel, canonical_hash
from pydantic import Field


class MpXpArtifact(RegistryModel):
    """Exact validated XP bytes plus immutable case, run and release identities."""

    artifact_id: str = Field(default="", description="Content-derived identity of the artifact and its release lineage")
    case_id: str = Field(min_length=1, description="Taxonomy case that submitted the exact formula")
    research_id: int | None = Field(default=None, ge=0, description="Taxonomy research identity, when authoring used a case")
    runtime_run_id: str | None = Field(
        default=None,
        min_length=32,
        max_length=32,
        description="Optional external Gateway run that requested the authoring pipeline",
    )
    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Parser covered by the formula")
    parser_release: int = Field(ge=0, description="Parser release used for official replay evidence")
    normalization_release: int = Field(ge=0, description="Normalization release used to derive the expected event")
    taxonomy_release: int = Field(ge=0, description="Published taxonomy release associated with the artifact")
    taxonomy: str = Field(min_length=1, description="Exact MP taxonomy reference used by rcc and normalizer-cli")
    formula_sha256: str = Field(default="", description="SHA-256 of exact UTF-8 formula.xp bytes")
    graph_sha256: str = Field(default="", description="SHA-256 of exact formulas_graph.json bytes")
    formula: bytes = Field(
        exclude=True,
        repr=False,
        description="Exact downloadable formula.xp bytes without newline normalization",
    )
    graph: bytes = Field(
        exclude=True,
        repr=False,
        description="Exact downloadable formulas_graph.json bytes produced by official rcc",
    )
    validation: dict = Field(description="Successful official compile and positive/negative replay report")
    created_at: str = Field(default="", description="ISO-8601 UTC persistence timestamp assigned by the owning service")

    def identified(self, *, taxonomy_release: int, created_at: str) -> "MpXpArtifact":
        """Bind immutable XP bytes to one release and derive their public artifact identity."""
        if not self.formula or not self.graph:
            raise ValueError("taxonomy_mp_artifact_content_required")
        formula_sha256 = hashlib.sha256(self.formula).hexdigest()
        graph_sha256 = hashlib.sha256(self.graph).hexdigest()
        if (
            self.validation.get("ok") is not True
            or self.validation.get("graph_ok") is not True
            or self.validation.get("replay_ok") is not True
        ):
            raise ValueError("taxonomy_mp_validation_failed")
        if (
            self.validation.get("formula_sha256") != formula_sha256
            or self.validation.get("graph_sha256") != graph_sha256
        ):
            raise ValueError("taxonomy_mp_artifact_mismatch")
        artifact_id = canonical_hash({
            "case_id": self.case_id,
            "research_id": self.research_id,
            "runtime_run_id": self.runtime_run_id,
            "parser_id": self.parser_id,
            "parser_release": self.parser_release,
            "normalization_release": self.normalization_release,
            "taxonomy_release": taxonomy_release,
            "taxonomy": self.taxonomy,
            "formula_sha256": formula_sha256,
            "graph_sha256": graph_sha256,
        })
        return self.model_copy(update={
            "artifact_id": artifact_id,
            "taxonomy_release": taxonomy_release,
            "formula_sha256": formula_sha256,
            "graph_sha256": graph_sha256,
            "created_at": created_at,
        })

    def public_dict(self) -> dict:
        """Return the allowlisted metadata and validation report without binary payloads."""
        return self.model_dump(mode="json")
