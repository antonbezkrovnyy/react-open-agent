"""Store exact validated MP SIEM XP artifacts with release lineage."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


JSON_VALUE = sa.JSON().with_variant(postgresql.JSONB, "postgresql")


revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "taxonomy_mp_xp_artifacts",
        sa.Column("artifact_id", sa.String(), primary_key=True),
        sa.Column("case_id", sa.String(), nullable=False, index=True),
        sa.Column("research_id", sa.Integer(), nullable=True),
        sa.Column("runtime_run_id", sa.String(), nullable=True, index=True),
        sa.Column("parser_id", sa.String(), nullable=False, index=True),
        sa.Column("parser_release", sa.Integer(), nullable=False),
        sa.Column("normalization_release", sa.Integer(), nullable=False),
        sa.Column("taxonomy_release", sa.Integer(), nullable=False, index=True),
        sa.Column("taxonomy", sa.String(), nullable=False),
        sa.Column("formula_sha256", sa.String(), nullable=False, index=True),
        sa.Column("graph_sha256", sa.String(), nullable=False),
        sa.Column("formula", sa.LargeBinary(), nullable=False),
        sa.Column("graph", sa.LargeBinary(), nullable=False),
        sa.Column("validation", JSON_VALUE, nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.UniqueConstraint(
            "taxonomy_release",
            "parser_id",
            name="uq_taxonomy_mp_xp_artifact_release_parser",
        ),
    )


def downgrade() -> None:
    op.drop_table("taxonomy_mp_xp_artifacts")
