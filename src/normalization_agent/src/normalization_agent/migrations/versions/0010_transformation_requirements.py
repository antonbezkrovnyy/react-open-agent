"""Add normalization-owned semantic transformation requirements."""

from alembic import op


revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS normalization_transformation_requirements ("
        "requirement_id VARCHAR NOT NULL PRIMARY KEY, "
        "dedup_key VARCHAR NOT NULL UNIQUE, "
        "parent_requirement_id VARCHAR, "
        "runtime_run_id VARCHAR, "
        "parser_requirement_id VARCHAR, "
        "parser_id VARCHAR NOT NULL, "
        "semantic_capability VARCHAR NOT NULL, "
        "status VARCHAR NOT NULL, "
        "revision INTEGER NOT NULL, "
        "base_parser_release INTEGER NOT NULL, "
        "base_normalization_release INTEGER NOT NULL, "
        "payload JSON NOT NULL, "
        "created_at VARCHAR NOT NULL, "
        "updated_at VARCHAR NOT NULL)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_normalization_transformation_parent "
        "ON normalization_transformation_requirements (parent_requirement_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_normalization_transformation_runtime "
        "ON normalization_transformation_requirements (runtime_run_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_normalization_transformation_parser "
        "ON normalization_transformation_requirements (parser_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_normalization_transformation_status "
        "ON normalization_transformation_requirements (status)"
    )


def downgrade() -> None:
    op.drop_table("normalization_transformation_requirements")
