"""Add pinned Iceberg table and snapshot identities to Factory materializations."""

from alembic import op
import sqlalchemy as sa


revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "taxonomy_factory_materializations",
        sa.Column("iceberg_table", sa.String(), nullable=True),
    )
    op.add_column(
        "taxonomy_factory_materializations",
        sa.Column("snapshot_id", sa.BigInteger(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("taxonomy_factory_materializations", "snapshot_id")
    op.drop_column("taxonomy_factory_materializations", "iceberg_table")
