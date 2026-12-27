"""Closed remote-execution configuration and graph transport models."""

from __future__ import annotations

import base64
from typing import Literal

from pydantic import Field

from mp_siem_sdk.domain.models import (
    MpEvidenceCase,
    MpGraphArtifact,
    MpReplayReport,
    MpResourceLimits,
    MpSiemSdkConfig,
    SdkModel,
)

MpProfile = Literal["mp_siem_8.0", "mp_siem_28.0"]


class MpRemoteConfig(MpResourceLimits):
    """Remote logical SDK profile; no caller-side executable, KB or secret locations."""

    profile: MpProfile = Field(description="Exact official SDK/taxonomy profile selected by the controller")

    def execution(self) -> "MpRemoteExecution":
        """Return the non-secret request identity and limits."""
        return MpRemoteExecution(
            profile=self.profile,
            limits=MpResourceLimits.model_validate(self.model_dump(exclude={"profile"})),
        )


class MpRemoteExecution(SdkModel):
    """One allowed server-side profile and its execution budgets."""

    profile: MpProfile = Field(description="Single official profile active in the target sidecar")
    limits: MpResourceLimits = Field(default_factory=MpResourceLimits, description="Bounded execution resources")


class MpValidateRequest(SdkModel):
    """Compile, replay and compare one formula against typed evidence."""

    execution: MpRemoteExecution = Field(description="Exact profile and bounded execution resources")
    formula: str = Field(min_length=1, description="Complete candidate formula.xp")
    evidence: list[MpEvidenceCase] = Field(description="Positive and negative official replay cases")


class MpCompileRequest(SdkModel):
    """Compile one formula with the server-owned official SDK profile."""

    execution: MpRemoteExecution = Field(description="Exact profile and bounded execution resources")
    formula: str = Field(min_length=1, description="Complete formula.xp to compile")


class MpGraphArtifactTransport(SdkModel):
    """Base64 graph bytes plus every identity field required to restore the artifact."""

    graph_bytes: str = Field(description="Base64-encoded exact formulas_graph.json bytes")
    graph_sha256: str = Field(description="SHA-256 of exact graph bytes")
    formula_sha256: str = Field(description="SHA-256 of exact source formula bytes")
    config_fingerprint: str = Field(description="Server-owned executable and supporting-file identity")
    environment_fingerprint: str = Field(description="Runtime-relevant environment identity without secrets")
    automatic_fields: frozenset[str] = Field(
        default_factory=frozenset, description="Official automatic fields excluded from ordinary event comparison"
    )

    @classmethod
    def from_artifact(cls, artifact: MpGraphArtifact) -> "MpGraphArtifactTransport":
        """Encode controller-owned graph bytes for HTTP transport."""
        return cls(
            graph_bytes=base64.b64encode(artifact.graph_bytes).decode("ascii"),
            graph_sha256=artifact.graph_sha256,
            formula_sha256=artifact.formula_sha256,
            config_fingerprint=artifact.config_fingerprint,
            environment_fingerprint=artifact.environment_fingerprint,
            automatic_fields=artifact.automatic_fields,
        )

    def to_artifact(self) -> MpGraphArtifact:
        """Decode exact bytes without trusting transport metadata over actual content."""
        return MpGraphArtifact(
            graph_bytes=base64.b64decode(self.graph_bytes.encode("ascii"), validate=True),
            graph_sha256=self.graph_sha256,
            formula_sha256=self.formula_sha256,
            config_fingerprint=self.config_fingerprint,
            environment_fingerprint=self.environment_fingerprint,
            automatic_fields=self.automatic_fields,
        )


class MpReplayRequest(SdkModel):
    """Replay typed evidence against an exact transported graph."""

    execution: MpRemoteExecution = Field(description="Exact profile and bounded execution resources")
    artifact: MpGraphArtifactTransport = Field(description="Exact compiled graph and its identity")
    evidence: list[MpEvidenceCase] = Field(description="RAW cases to execute through official normalizer")


class MpCompareRequest(SdkModel):
    """Apply current expectations to an expectation-independent replay report."""

    replayed: MpReplayReport = Field(description="Expectation-independent official replay observations")
    evidence: list[MpEvidenceCase] = Field(description="Current expected outcomes compared by code")


ExecutionConfig = MpSiemSdkConfig | MpRemoteConfig
