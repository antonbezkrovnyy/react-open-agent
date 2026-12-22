"""Add compressed taxonomy traces with external runtime-run correlation."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


JSON_VALUE = sa.JSON().with_variant(postgresql.JSONB, "postgresql")


revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "taxonomy_traces",
        sa.Column("trace_id", sa.String(), primary_key=True),
        sa.Column("runtime_run_id", sa.String(), nullable=True, index=True),
        sa.Column("case_id", sa.String(), nullable=True, index=True),
        sa.Column("research_id", sa.String(), nullable=True),
        sa.Column("parser_id", sa.String(), nullable=False, index=True),
        sa.Column("status", sa.String(), nullable=False, index=True),
        sa.Column("parser_release", sa.Integer(), nullable=False),
        sa.Column("normalization_release", sa.Integer(), nullable=False),
        sa.Column("taxonomy_release", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(), nullable=False),
        sa.Column("content_encoding", sa.String(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("bytes", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
    )
    op.create_table(
        "taxonomy_analysis_runs",
        sa.Column("analysis_id", sa.String(), primary_key=True),
        sa.Column("runtime_run_id", sa.String(), nullable=True, index=True),
        sa.Column("trigger", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, index=True),
        sa.Column("base_release", sa.Integer(), nullable=False),
        sa.Column("parser_ids", JSON_VALUE, nullable=False),
        sa.Column("new_parser_ids", JSON_VALUE, nullable=False),
        sa.Column("trace_ids", JSON_VALUE, nullable=False),
        sa.Column("feedback_ids", JSON_VALUE, nullable=False),
        sa.Column("report", JSON_VALUE, nullable=False),
        sa.Column("error", sa.String(), nullable=True),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.Column("finished_at", sa.String(), nullable=True),
    )
    op.create_table(
        "taxonomy_analysis_findings",
        sa.Column("finding_id", sa.String(), primary_key=True),
        sa.Column("analysis_id", sa.String(), nullable=False, index=True),
        sa.Column("category", sa.String(), nullable=False),
        sa.Column("problem", sa.Text(), nullable=False),
        sa.Column("minimal_change", sa.Text(), nullable=False),
        sa.Column("required_tests", JSON_VALUE, nullable=False),
        sa.Column("affected_packages", JSON_VALUE, nullable=False),
        sa.Column("confidence", sa.String(), nullable=False),
        sa.Column("evidence", JSON_VALUE, nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("taxonomy_analysis_findings")
    op.drop_table("taxonomy_analysis_runs")
    op.drop_table("taxonomy_traces")
