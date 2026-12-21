"""Environment binding for the optional coordinated workflow."""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Workflow-owned operational controls; agent target modes stay with their controllers."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True)

    output_dir: str = Field(
        default="tmp/coordinated_workflow",
        validation_alias="COORDINATED_WORKFLOW_OUTPUT_DIR",
    )
    normalization_checkpoint_interval: int = Field(
        default=10,
        gt=0,
        validation_alias="COORDINATED_WORKFLOW_NORMALIZATION_CHECKPOINT_INTERVAL",
    )
    taxonomy_recursion_limit: int = Field(
        default=140,
        gt=0,
        validation_alias="COORDINATED_WORKFLOW_TAXONOMY_RECURSION_LIMIT",
    )
