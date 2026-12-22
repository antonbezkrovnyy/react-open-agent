"""Add the independent model-authored Factory control-plane registry."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


JSON_VALUE = sa.JSON().with_variant(postgresql.JSONB, "postgresql")


def upgrade() -> None:
    op.create_table(
        "taxonomy_factory_releases",
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(), nullable=False),
        sa.Column("payload", JSON_VALUE, nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("version"),
    )
    op.create_table(
        "taxonomy_factory_drafts",
        sa.Column("draft_id", sa.String(), nullable=False),
        sa.Column("base_release", sa.Integer(), nullable=False),
        sa.Column("base_content_hash", sa.String(), nullable=False),
        sa.Column("payload", JSON_VALUE, nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("report", JSON_VALUE, nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("draft_id"),
    )
    op.execute(
        "INSERT INTO taxonomy_metadata (key, value) VALUES ('factory_active_release', '0') "
        "ON CONFLICT (key) DO NOTHING"
    )


def downgrade() -> None:
    op.drop_table("taxonomy_factory_drafts")
    op.drop_table("taxonomy_factory_releases")
    op.execute("DELETE FROM taxonomy_metadata WHERE key = 'factory_active_release'")
