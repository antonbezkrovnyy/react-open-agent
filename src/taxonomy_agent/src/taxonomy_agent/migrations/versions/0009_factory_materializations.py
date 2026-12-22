"""Add lazy Parquet module projection generations and physical readiness."""

from alembic import op
import sqlalchemy as sa


revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "taxonomy_factory_materializations",
        sa.Column("generation_id", sa.String(), nullable=False),
        sa.Column("file_id", sa.String(), nullable=False),
        sa.Column("tenant_id", sa.String(), nullable=False),
        sa.Column("module_name", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("factory_release", sa.Integer(), nullable=False),
        sa.Column("factory_content_hash", sa.String(), nullable=False),
        sa.Column("module_content_hash", sa.String(), nullable=False),
        sa.Column("schema_content_hash", sa.String(), nullable=False),
        sa.Column("range_start", sa.String(), nullable=False),
        sa.Column("range_end", sa.String(), nullable=False),
        sa.Column("source_set_hash", sa.String(), nullable=False),
        sa.Column("physical_sha256", sa.String(), nullable=True),
        sa.Column("bytes", sa.Integer(), nullable=True),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("min_received", sa.String(), nullable=True),
        sa.Column("max_received", sa.String(), nullable=True),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("failure", sa.Text(), nullable=True),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("generation_id"),
    )
    op.execute(
        "CREATE INDEX ix_factory_materialization_coverage ON taxonomy_factory_materializations "
        "(tenant_id, module_name, kind, factory_release, range_start, range_end, state)"
    )


def downgrade() -> None:
    op.drop_table("taxonomy_factory_materializations")
