"""Shared local/remote client contract with explicit config-mode checks."""

from __future__ import annotations

from typing import Protocol, Sequence

from mp_siem_sdk.domain.models import (
    MpCompileReport,
    MpEvidenceCase,
    MpGraphArtifact,
    MpReplayReport,
    MpSiemSdkConfig,
    MpValidationReport,
)
from mp_siem_sdk.domain.remote import ExecutionConfig, MpRemoteConfig
from mp_siem_sdk.services.validate import MpSiemSdk


class MpSdkClient(Protocol):
    """The four operations consumed by all three agents and Taxonomy publication."""

    def validate(
        self,
        formula: str,
        evidence: Sequence[MpEvidenceCase],
        config: ExecutionConfig,
    ) -> MpValidationReport: ...

    def compile_formula(self, formula: str, config: ExecutionConfig) -> MpCompileReport: ...

    def replay(
        self,
        artifact: MpGraphArtifact,
        evidence: Sequence[MpEvidenceCase],
        config: ExecutionConfig,
    ) -> MpReplayReport: ...

    def compare(self, replayed: MpReplayReport, evidence: Sequence[MpEvidenceCase]) -> MpValidationReport: ...

    def clear_cache(self) -> None: ...


class LocalMpSiemSdk:
    """Delegate to the existing process runner only with a real local config."""

    def __init__(self, sdk: MpSiemSdk) -> None:
        self._sdk = sdk

    @staticmethod
    def _local(config: ExecutionConfig) -> MpSiemSdkConfig:
        if not isinstance(config, MpSiemSdkConfig):
            raise ValueError("mp_sdk_config_invalid:remote_config_without_local_execution")
        return config

    def validate(
        self,
        formula: str,
        evidence: Sequence[MpEvidenceCase],
        config: ExecutionConfig,
    ) -> MpValidationReport:
        return self._sdk.validate(formula, evidence, self._local(config))

    def compile_formula(self, formula: str, config: ExecutionConfig) -> MpCompileReport:
        return self._sdk.compile_formula(formula, self._local(config))

    def replay(
        self,
        artifact: MpGraphArtifact,
        evidence: Sequence[MpEvidenceCase],
        config: ExecutionConfig,
    ) -> MpReplayReport:
        return self._sdk.replay(artifact, evidence, self._local(config))

    def compare(self, replayed: MpReplayReport, evidence: Sequence[MpEvidenceCase]) -> MpValidationReport:
        return self._sdk.compare(replayed, evidence)

    def clear_cache(self) -> None:
        self._sdk.clear_cache()


def require_remote_config(config: ExecutionConfig) -> MpRemoteConfig:
    """Reject accidental local paths/config at the remote boundary."""
    if not isinstance(config, MpRemoteConfig):
        raise ValueError("mp_sdk_config_invalid:local_config_with_remote_execution")
    return config
