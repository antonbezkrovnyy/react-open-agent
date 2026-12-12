from pydantic import ConfigDict, Field

from parser_agent.domain.models.primitives import RegistryModel


class ToolResult(RegistryModel):
    """Маркерная обёртка ответов инструментов агента."""

    model_config = ConfigDict(extra="allow")

    schema_version: str = Field(default="1.0", description="Версия схемы результата")
