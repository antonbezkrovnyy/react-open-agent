"""Versioned envelope shared by all taxonomy agent tool responses."""

from pydantic import ConfigDict, Field

from parser_agent.domain.models.primitives import RegistryModel


class ToolResult(RegistryModel):
    """Open tool payload with a stable envelope version."""

    model_config = ConfigDict(extra="allow")

    schema_version: str = Field(default="1.0", description="Tool response envelope schema version")
