"""Create Gateway-owned external runtime and stage audit records.

Revision ID: 0001_runtime_runs
Revises:
Create Date: 2026-12-22
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0001_runtime_runs"
down_revision = None
branch_labels = None
depends_on = None

JSON_VALUE = sa.JSON().with_variant(postgresql.JSONB, "postgresql")


def upgrade() -> None:
    op.create_table(
        "runtime_gateway_runs",
        sa.Column("runtime_run_id", sa.String(length=32), primary_key=True),
        sa.Column("raw_sha256", sa.String(length=64), nullable=False),
        sa.Column("target", sa.String(length=16), nullable=False),
        sa.Column("authoring", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("parser_id", sa.String(length=255), nullable=True),
        sa.Column("result", JSON_VALUE, nullable=True),
        sa.Column("error", JSON_VALUE, nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.Column("finished_at", sa.Text(), nullable=True),
        sa.Index("ix_runtime_runs_status", "status"),
    )
    op.create_table(
        "runtime_gateway_stage_runs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "runtime_run_id",
            sa.String(length=32),
            sa.ForeignKey("runtime_gateway_runs.runtime_run_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("stage", sa.String(length=48), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("agent_case_id", sa.String(length=64), nullable=True),
        sa.Column("research_id", sa.String(length=64), nullable=True),
        sa.Column("release", sa.Integer(), nullable=True),
        sa.Column("open_feedback", sa.Integer(), nullable=True),
        sa.Column("error", JSON_VALUE, nullable=True),
        sa.Column("started_at", sa.Text(), nullable=False),
        sa.Column("finished_at", sa.Text(), nullable=True),
        sa.UniqueConstraint("runtime_run_id", "stage", "attempt", name="uq_runtime_stage_attempt"),
        sa.Index("ix_runtime_stage_run", "runtime_run_id", "id"),
    )


def downgrade() -> None:
    op.drop_table("runtime_gateway_stage_runs")
    op.drop_table("runtime_gateway_runs")
