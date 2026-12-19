"""Package-local coordinated-event payload used only for RuBackup onboarding cases."""

from typing import Literal

from pydantic import Field

from parser_agent.domain.models.primitives import NAME, RegistryModel


COORDINATED_RUBACKUP_PARSER_ID = "rubackup.603.pool_group_deleted"
"""Only parser scope that may carry the neutral coordinated RuBackup event payload."""


class CoordinatedEventPayload(RegistryModel):
    """Neutral EventFacts-equivalent payload assembled without importing rule_orchestration."""

    event_kind: Literal["pool_group_deleted"] = Field(description="Neutral RuBackup pool-group deletion event kind")
    actor: Literal["account"] = Field(description="Neutral account actor performing the deletion")
    account_name: str = Field(pattern=NAME.pattern, description="Logical string value containing the acting account name")
    operation: Literal["delete"] = Field(description="Neutral delete operation")
    object_kind: Literal["pool_group"] = Field(description="Neutral backup pool-group object kind")
    result: Literal["success"] = Field(description="Neutral successful operation result")
    product: str = Field(min_length=1, description="Neutral product name without MP vendor normalization")
    source_category: Literal["backup_server"] = Field(description="Neutral backup-server infrastructure category")
    importance: Literal["informational"] = Field(description="Neutral informational importance")
    event_source: str = Field(pattern=NAME.pattern, description="Logical string value containing the emitting host or address")
    source_ip: str = Field(pattern=NAME.pattern, description="Logical IP value parsed from the source path")
    event_time: str = Field(pattern=NAME.pattern, description="Logical timestamp value representing when the event occurred")
