"""Add Taxonomy-owned semantic requirements with upstream closing lineage."""

from alembic import op


revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE IF NOT EXISTS taxonomy_semantic_requirements ("
        "requirement_id VARCHAR NOT NULL PRIMARY KEY, "
        "dedup_key VARCHAR NOT NULL UNIQUE, "
        "upstream_requirement_id VARCHAR, "
        "runtime_run_id VARCHAR, "
        "parser_id VARCHAR NOT NULL, "
        "semantic_capability VARCHAR NOT NULL, "
        "status VARCHAR NOT NULL, "
        "revision INTEGER NOT NULL, "
        "base_parser_release INTEGER NOT NULL, "
        "base_normalization_release INTEGER NOT NULL, "
        "base_taxonomy_release INTEGER NOT NULL, "
        "payload JSON NOT NULL, "
        "created_at VARCHAR NOT NULL, "
        "updated_at VARCHAR NOT NULL)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_taxonomy_semantic_runtime "
        "ON taxonomy_semantic_requirements (runtime_run_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_taxonomy_semantic_parser "
        "ON taxonomy_semantic_requirements (parser_id)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_taxonomy_semantic_status "
        "ON taxonomy_semantic_requirements (status)"
    )


def downgrade() -> None:
    op.drop_table("taxonomy_semantic_requirements")
