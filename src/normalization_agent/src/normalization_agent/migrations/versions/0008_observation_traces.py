"""Durable compressed normalization traces correlated with external runtime runs."""

from alembic import op

from normalization_agent.storage.models import Base


revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.tables["normalization_traces"].create(op.get_bind(), checkfirst=True)
    Base.metadata.tables["normalization_analysis_runs"].create(op.get_bind(), checkfirst=True)
    Base.metadata.tables["normalization_analysis_findings"].create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    Base.metadata.tables["normalization_analysis_findings"].drop(op.get_bind(), checkfirst=True)
    Base.metadata.tables["normalization_analysis_runs"].drop(op.get_bind(), checkfirst=True)
    Base.metadata.tables["normalization_traces"].drop(op.get_bind(), checkfirst=True)
