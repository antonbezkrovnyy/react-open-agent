from pydantic import ConfigDict

from .primitives import RegistryModel


class ToolResult(RegistryModel):
    model_config = ConfigDict(extra="allow")

    schema_version: str = "1.0"


class InspectResult(ToolResult):
    pass


class ExecuteResult(ToolResult):
    pass


class SaveDraftResult(ToolResult):
    pass


class ValidateResult(ToolResult):
    pass


class PublishResult(ToolResult):
    pass


class FeedbackResult(ToolResult):
    pass


class WebSearchResult(ToolResult):
    pass
