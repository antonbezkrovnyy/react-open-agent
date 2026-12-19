"""Environment-based official SDK configuration for controller-owned agent tools."""

import os
from pathlib import Path
from typing import TypeVar

from pydantic import ValidationError

from mp_siem_sdk.domain.models import MpSiemSdkConfig

Number = TypeVar("Number", int, float)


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

    def number(name: str, default: str, kind: type[Number]) -> Number:
        raw = os.getenv(name, default)
        try:
            return kind(raw)  # type: ignore[arg-type]
        except ValueError as error:
            raise ValueError(f"mp_sdk_config_invalid:{name}") from error

    def boolean(name: str, default: bool) -> bool:
        raw = os.getenv(name)
        if raw is None:
            return default
        return raw.strip().casefold() not in {"0", "false", "no", "off"}

    try:
        return MpSiemSdkConfig(
            normalizer_cli=required("MP_SIEM_SDK_NORMALIZER_CLI"),
            rcc=required("MP_SIEM_SDK_RCC"),
            taxonomy=required("MP_SIEM_SDK_TAXONOMY"),
            knowledge_base=required("MP_SIEM_SDK_KB"),
            schema_file=optional("MP_SIEM_SDK_SCHEMA"),
            appendix=optional("MP_SIEM_SDK_APPENDIX"),
            lib_path=optional("MP_SIEM_SDK_LIB_PATH"),
            dotnet_root=optional("MP_SIEM_SDK_DOTNET_ROOT"),
            timeout_seconds=number("MP_SIEM_SDK_TIMEOUT_SECONDS", "30", float),
            overall_timeout_seconds=number("MP_SIEM_SDK_OVERALL_TIMEOUT_SECONDS", "120", float),
            max_cases=number("MP_SIEM_SDK_MAX_CASES", "100", int),
            max_formula_bytes=number("MP_SIEM_SDK_MAX_FORMULA_BYTES", "1000000", int),
            max_raw_bytes=number("MP_SIEM_SDK_MAX_RAW_BYTES", "1000000", int),
            max_graph_bytes=number("MP_SIEM_SDK_MAX_GRAPH_BYTES", "64000000", int),
            max_support_file_bytes=number("MP_SIEM_SDK_MAX_SUPPORT_FILE_BYTES", "16000000", int),
            max_output_bytes=number("MP_SIEM_SDK_MAX_OUTPUT_BYTES", "16000000", int),
            trace_rejected_only=boolean("MP_SIEM_SDK_TRACE_REJECTED_ONLY", True),
        )
    except ValidationError as error:
        fields = ".".join(str(part) for item in error.errors() for part in item["loc"])
        raise ValueError(f"mp_sdk_config_invalid:environment:{fields}") from error
