"""Neutral event semantics and exact semantic expectations for RuBackup."""

from typing import Literal

from pydantic import Field

from parser_agent.domain.models.primitives import RegistryModel
from rule_orchestration.domain.models.operations import ValueName


class EventFacts(RegistryModel):
    """Target-neutral event meaning with references to typed logical values."""

    event_kind: Literal["pool_group_deleted"] = Field(description="Neutral event type independent of target identifiers")
    actor: Literal["account"] = Field(description="Kind of participant performing the operation")
    account_name: ValueName = Field(description="Logical string value containing the acting account name")
    operation: Literal["delete"] = Field(description="Neutral operation performed by the actor")
    object_kind: Literal["pool_group"] = Field(description="Neutral kind of object being deleted")
    result: Literal["success"] = Field(description="Neutral result of the delete operation")
    product: str = Field(min_length=1, description="Neutral product name, not a target-normalized vendor string")
    source_category: Literal["backup_server"] = Field(description="Neutral source infrastructure category")
    importance: Literal["informational"] = Field(description="Neutral informational importance of the event")
    event_source: ValueName = Field(description="Logical string value containing the emitting host or address")
    source_ip: ValueName = Field(description="Logical IP value parsed from the source path")
    event_time: ValueName = Field(description="Logical timestamp value representing when the event occurred")


class ExpectedEventFacts(RegistryModel):
    """Concrete neutral event values expected from one positive evidence observation."""

    event_kind: Literal["pool_group_deleted"] = Field(description="Expected neutral event type")
    actor: Literal["account"] = Field(description="Expected actor kind")
    account_name: str | None = Field(description="Expected account name, or null when the optional capture is absent")
    operation: Literal["delete"] = Field(description="Expected neutral operation")
    object_kind: Literal["pool_group"] = Field(description="Expected neutral object kind")
    result: Literal["success"] = Field(description="Expected neutral operation result")
    product: str = Field(min_length=1, description="Expected neutral product name")
    source_category: Literal["backup_server"] = Field(description="Expected neutral source category")
    importance: Literal["informational"] = Field(description="Expected neutral importance")
    event_source: str = Field(min_length=1, description="Expected emitting host or address")
    source_ip: str | None = Field(description="Expected parsed source IP, or null when optional source text is absent")
    event_time: str = Field(min_length=1, description="Expected timezone-aware ISO event timestamp")
