from alembic import op

from parser_agent.storage.models import Base


revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.tables["parser_observation_traces"].create(op.get_bind(), checkfirst=True)
    Base.metadata.tables["parser_analysis_runs"].create(op.get_bind(), checkfirst=True)
    Base.metadata.tables["parser_analysis_findings"].create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    Base.metadata.tables["parser_analysis_findings"].drop(op.get_bind(), checkfirst=True)
    Base.metadata.tables["parser_analysis_runs"].drop(op.get_bind(), checkfirst=True)
    Base.metadata.tables["parser_observation_traces"].drop(op.get_bind(), checkfirst=True)
