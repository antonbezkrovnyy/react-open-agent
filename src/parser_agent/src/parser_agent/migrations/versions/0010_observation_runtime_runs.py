"""Correlate parser observation traces with external runtime runs."""

from alembic import op


revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE parser_observation_traces ADD COLUMN IF NOT EXISTS runtime_run_id VARCHAR")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_parser_observation_traces_runtime_run "
        "ON parser_observation_traces (runtime_run_id)"
    )
    op.execute("ALTER TABLE parser_analysis_runs ADD COLUMN IF NOT EXISTS runtime_run_id VARCHAR")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_parser_analysis_runs_runtime_run "
        "ON parser_analysis_runs (runtime_run_id)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_parser_analysis_runs_runtime_run")
    op.execute("ALTER TABLE parser_analysis_runs DROP COLUMN IF EXISTS runtime_run_id")
    op.execute("DROP INDEX IF EXISTS ix_parser_observation_traces_runtime_run")
    op.execute("ALTER TABLE parser_observation_traces DROP COLUMN IF EXISTS runtime_run_id")
