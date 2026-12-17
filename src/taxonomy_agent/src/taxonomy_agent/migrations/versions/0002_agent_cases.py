"""Add consumed taxonomy case, per-run research and capability feedback tables."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

JSON_VALUE = sa.JSON().with_variant(postgresql.JSONB, "postgresql")


def upgrade() -> None:
    op.create_table(
        "taxonomy_cases",
        sa.Column("case_id", sa.String(), nullable=False),
        sa.Column("parser_id", sa.String(), nullable=False),
        sa.Column("raw", sa.Text(), nullable=False),
        sa.Column("base_release", sa.Integer(), nullable=False),
        sa.Column("parser_release", sa.Integer(), nullable=False),
        sa.Column("normalization_release", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("research_id", sa.Integer(), nullable=True),
        sa.Column("payload", JSON_VALUE, nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("case_id"),
    )
    op.create_index("ix_taxonomy_cases_parser_id", "taxonomy_cases", ["parser_id"])
    op.create_index("ix_taxonomy_cases_status", "taxonomy_cases", ["status"])
    op.create_table(
        "taxonomy_research",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("case_id", sa.String(), nullable=True),
        sa.Column("parser_id", sa.String(), nullable=False),
        sa.Column("base_release", sa.Integer(), nullable=False),
        sa.Column("parser_release", sa.Integer(), nullable=False),
        sa.Column("normalization_release", sa.Integer(), nullable=False),
        sa.Column("task", sa.Text(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("observation", JSON_VALUE, nullable=False),
        sa.Column("response", JSON_VALUE, nullable=False),
        sa.Column("model_metrics", JSON_VALUE, nullable=False),
        sa.Column("draft_id", sa.String(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id"),
    )
    op.create_index("ix_taxonomy_research_run_id", "taxonomy_research", ["run_id"])
    op.create_index("ix_taxonomy_research_case_id", "taxonomy_research", ["case_id"])
    op.create_index("ix_taxonomy_research_parser_id", "taxonomy_research", ["parser_id"])
    op.create_index("ix_taxonomy_research_status", "taxonomy_research", ["status"])
    op.create_table(
        "taxonomy_feedback",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("dedup_key", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=True),
        sa.Column("case_id", sa.String(), nullable=True),
        sa.Column("category", sa.String(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("evidence", JSON_VALUE, nullable=False),
        sa.Column("blocking", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("occurrences", sa.Integer(), nullable=False),
        sa.Column("proposed_contract", sa.Text(), nullable=False),
        sa.Column("details", JSON_VALUE, nullable=False),
        sa.Column("resolution", sa.Text(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("updated_at", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedup_key"),
    )
    op.create_index("ix_taxonomy_feedback_run_id", "taxonomy_feedback", ["run_id"])
    op.create_index("ix_taxonomy_feedback_case_id", "taxonomy_feedback", ["case_id"])
    op.create_index("ix_taxonomy_feedback_category", "taxonomy_feedback", ["category"])
    op.create_index("ix_taxonomy_feedback_status", "taxonomy_feedback", ["status"])


def downgrade() -> None:
    op.drop_table("taxonomy_feedback")
    op.drop_table("taxonomy_research")
    op.drop_table("taxonomy_cases")
