"""Create the consumed taxonomy storage and public-runtime schema."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


JSON_VALUE = sa.JSON().with_variant(postgresql.JSONB, "postgresql")


def upgrade() -> None:
    op.create_table(
        "taxonomy_metadata",
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("value", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )
    op.create_table(
        "taxonomy_releases",
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(), nullable=False),
        sa.Column("normalization_release", sa.Integer(), nullable=False),
        sa.Column("payload", JSON_VALUE, nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("version"),
    )
    op.create_table(
        "taxonomy_drafts",
        sa.Column("draft_id", sa.String(), nullable=False),
        sa.Column("base_release", sa.Integer(), nullable=False),
        sa.Column("normalization_release", sa.Integer(), nullable=False),
        sa.Column("payload", JSON_VALUE, nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("report", JSON_VALUE, nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("draft_id"),
    )
    op.create_table(
        "taxonomy_semantic_embeddings",
        sa.Column("document_id", sa.String(), nullable=False),
        sa.Column("model_name", sa.String(), nullable=False),
        sa.Column("content_hash", sa.String(), nullable=False),
        sa.Column("vector", JSON_VALUE, nullable=False),
        sa.PrimaryKeyConstraint("document_id", "model_name"),
    )
    op.execute(
        "INSERT INTO taxonomy_metadata (key, value) VALUES ('active_release', '0') "
        "ON CONFLICT (key) DO NOTHING"
    )
    op.execute(
        "INSERT INTO taxonomy_metadata (key, value) VALUES ('registry_format', 'taxonomy-v1') "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
    )


def downgrade() -> None:
    op.drop_table("taxonomy_semantic_embeddings")
    op.drop_table("taxonomy_drafts")
    op.drop_table("taxonomy_releases")
    op.drop_table("taxonomy_metadata")
