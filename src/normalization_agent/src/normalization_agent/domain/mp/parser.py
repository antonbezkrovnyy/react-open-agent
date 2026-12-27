"""Parser-owned MP observation contract consumed without Native ParserDefinition objects."""

from pydantic import Field, model_validator

from parser_agent.domain.models.primitives import PARSER_ID, RegistryModel
from parser_agent.domain.models.registry import FieldSpec
from parser_agent.domain.models.research import PARSER_OBSERVATION_FIELDS
from parser_agent.domain.mp.response import MP_XP_FAMILY


class MpParserDefinition(RegistryModel):
    """One exact RAW, formula revision and Parser observation used by Normalization."""

    parser_id: str = Field(pattern=PARSER_ID.pattern, description="Hierarchical parser identity shared with downstream agents")
    family: str = Field(pattern=MP_XP_FAMILY.pattern, description="Parser family supplied by the MP Parser")
    description: str = Field(default="", description="Parser-owned event description from the submitted formula case")
    negative_evidence: list[str] = Field(
        default_factory=list,
        description="Exact rejected RAW cases retained from successful official Parser replay",
    )
    formula_sha256: str = Field(pattern=r"^[0-9a-f]{64}$", description="Exact validated formula revision identity")
    formula: str = Field(default="", description="Exact Parser-owned formula.xp bytes available for downstream composition")
    raw: str = Field(min_length=1, description="Exact RAW that produced the observation through official replay")
    observation: dict[str, object] = Field(description="Parser-owned msgid and time from official replay")
    observations: dict[str, dict[str, object]] = Field(description="Exact official observations for every profile evidence RAW")
    record_schema: list[FieldSpec] = Field(description="Capture schema derived from the Parser observation")
    layers: list[dict] = Field(default_factory=list, description="No Native parser layers are present in the MP contract")
    applicability: list[dict] = Field(default_factory=list, description="No Native applicability conditions are present")
    evidence: list[dict] = Field(description="The exact RAW and expected observation as one replay proof")

    @model_validator(mode="after")
    def check_observation(self):
        if any(set(observation) != PARSER_OBSERVATION_FIELDS for observation in self.observations.values()):
            raise ValueError("mp_parser_observation_scope")
        if self.observations.get(self.raw) != self.observation:
            raise ValueError("mp_parser_evidence_mismatch")
        expected = [{"raw": raw, "expected": observation} for raw, observation in self.observations.items()]
        if self.evidence != expected:
            raise ValueError("mp_parser_evidence_mismatch")
        return self

    @classmethod
    def from_observation(
        cls,
        *,
        parser_id: str,
        family: str,
        formula_sha256: str,
        raw: str,
        observation: dict[str, object],
        observations: dict[str, dict[str, object]] | None = None,
        description: str = "",
        negative_evidence: list[str] | None = None,
        formula: str = "",
    ) -> "MpParserDefinition":
        observation_map = dict(observations or {raw: observation})
        record_schema = [
            FieldSpec(
                name=name,
                source=f"$.{name}",
                type="timestamp" if name == "time" else "string",
                description=f"Parser-owned {name} from the validated MP observation",
                required=True,
                category="dynamic",
            )
            for name in sorted(observation)
        ]
        return cls(
            parser_id=parser_id,
            family=family,
            description=description,
            negative_evidence=list(negative_evidence or []),
            formula_sha256=formula_sha256,
            formula=formula,
            raw=raw,
            observation=observation,
            observations=observation_map,
            record_schema=record_schema,
            evidence=[{"raw": raw, "expected": expected} for raw, expected in observation_map.items()],
        )

    @property
    def required_fields(self) -> list[str]:
        return [field.name for field in self.record_schema if field.required]

    def output_contract(self) -> dict:
        return {
            "parser_id": self.parser_id,
            "family": self.family,
            "parser_release": 0,
            "schema_version": self.formula_sha256,
            "outcomes": ["parsed", "rejected"],
            "evidence": len(self.evidence),
            "fields": [
                {
                    "name": field.name,
                    "type": field.type,
                    "required": field.required,
                    "nullable": False,
                    "coverage": 1.0,
                }
                for field in self.record_schema
            ],
        }


class MpParserSnapshot(RegistryModel):
    """Minimal snapshot of one MP formula revision, never a Native Registry snapshot."""

    version: int = Field(default=0, ge=0, description="MP uses formula SHA-256 instead of a numeric Parser release")
    parsers: list[MpParserDefinition] = Field(min_length=1, description="Exact Parser observations for all active Normalization profiles")
    literals: list[dict] = Field(default_factory=list, description="No Native literals are shared with Normalization")
    atoms: list[dict] = Field(default_factory=list, description="No Native atoms are shared with Normalization")
    composites: list[dict] = Field(default_factory=list, description="No Native composites are shared with Normalization")

    @classmethod
    def from_observation(
        cls,
        *,
        parser_id: str,
        family: str,
        formula_sha256: str,
        raw: str,
        observation: dict[str, object],
        observations: dict[str, dict[str, object]] | None = None,
        description: str = "",
        negative_evidence: list[str] | None = None,
        formula: str = "",
    ) -> "MpParserSnapshot":
        observation_map = dict(observations or {raw: observation})
        parser = MpParserDefinition.from_observation(
            parser_id=parser_id,
            family=family,
            formula_sha256=formula_sha256,
            raw=raw,
            observation=observation,
            observations=observation_map,
            description=description,
            negative_evidence=negative_evidence,
            formula=formula,
        )
        return cls(parsers=[parser])

    @classmethod
    def from_parsers(cls, parsers: list[MpParserDefinition]) -> "MpParserSnapshot":
        return cls(parsers=parsers)
