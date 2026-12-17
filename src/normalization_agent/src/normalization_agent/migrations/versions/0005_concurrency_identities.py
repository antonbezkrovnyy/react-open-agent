"""Enforce deterministic feedback and requirement identities for atomic upserts."""
from alembic import op


revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # IF NOT EXISTS also tolerates schemas created directly from current metadata.
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_normalization_feedback_open_dedup "
        "ON normalization_feedback (dedup_key) WHERE status = 'open'"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_extraction_requirements_dedup_key "
        "ON extraction_requirements (dedup_key)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_extraction_requirements_dedup_key")
    op.execute("DROP INDEX IF EXISTS uq_normalization_feedback_open_dedup")
