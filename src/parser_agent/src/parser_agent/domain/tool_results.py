from pydantic import ConfigDict

from .primitives import RegistryModel


class ToolResult(RegistryModel):
    model_config = ConfigDict(extra="allow")

    schema_version: str = "1.0"
