"""Environment-based official SDK configuration for controller-owned agent tools."""

import os
from pathlib import Path

from mp_siem_sdk.domain.models import MpSiemSdkConfig


def config_from_env() -> MpSiemSdkConfig:
    """Build SDK config without exposing host paths to the model."""
    def required(name: str) -> Path:
        value = os.getenv(name)
        if not value:
            raise ValueError(f"mp_sdk_config_invalid:missing_env:{name}")
        return Path(value)

    def optional(name: str) -> Path | None:
        value = os.getenv(name)
        return Path(value) if value else None

    timeout = float(os.getenv("MP_SIEM_SDK_TIMEOUT_SECONDS", "30"))
    return MpSiemSdkConfig(
        normalizer_cli=required("MP_SIEM_SDK_NORMALIZER_CLI"),
        rcc=required("MP_SIEM_SDK_RCC"),
        taxonomy=required("MP_SIEM_SDK_TAXONOMY"),
        knowledge_base=required("MP_SIEM_SDK_KB"),
        schema_file=optional("MP_SIEM_SDK_SCHEMA"),
        appendix=optional("MP_SIEM_SDK_APPENDIX"),
        lib_path=optional("MP_SIEM_SDK_LIB_PATH"),
        dotnet_root=optional("MP_SIEM_SDK_DOTNET_ROOT"),
        timeout_seconds=timeout,
    )
