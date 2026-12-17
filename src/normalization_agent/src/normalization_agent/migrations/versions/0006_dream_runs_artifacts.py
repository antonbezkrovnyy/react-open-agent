"""Durable Dream identities, leases, retries and compressed artifact storage."""
from alembic import op
from sqlalchemy import inspect
import sqlalchemy as sa

from normalization_agent.storage.db import JSON_VALUE
from normalization_agent.storage.models import Base

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

_NEW_COLUMNS = {
    "dream_run_id": sa.Column("dream_run_id", sa.String(), nullable=True),
    "task_key": sa.Column("task_key", sa.String(), nullable=True),
    "trigger": sa.Column("trigger", sa.String(), nullable=True),
    "mode": sa.Column("mode", sa.String(), nullable=True),
    "options": sa.Column("options", JSON_VALUE, nullable=True),
    "manifest": sa.Column("manifest", JSON_VALUE, nullable=True),
    "metrics": sa.Column("metrics", JSON_VALUE, nullable=True),
    "trace_path": sa.Column("trace_path", sa.String(), nullable=True),
    "error": sa.Column("error", sa.Text(), nullable=True),
    "retry_of": sa.Column("retry_of", sa.String(), nullable=True),
    "lease_owner": sa.Column("lease_owner", sa.String(), nullable=True),
    "next_retry_at": sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
    "lease_expires_at": sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    "started_at": sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
    "finished_at": sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    if inspector.has_table("normalization_dream_runs"):
        existing = {column["name"] for column in inspector.get_columns("normalization_dream_runs")}
        for name, column in _NEW_COLUMNS.items():
            if name not in existing:
                op.add_column("normalization_dream_runs", column)
        # 0001 intentionally creates the current table object on an empty DB, while
        # a real 0005 upgrade needs these guarded ADD COLUMN statements and backfill.
        op.execute("UPDATE normalization_dream_runs SET dream_run_id = 'legacy-' || CAST(id AS TEXT) WHERE dream_run_id IS NULL")
        op.execute("UPDATE normalization_dream_runs SET task_key = 'legacy:' || CAST(id AS TEXT) WHERE task_key IS NULL OR task_key = ''")
        op.execute("UPDATE normalization_dream_runs SET mode = CASE WHEN applied THEN 'apply' ELSE 'review' END WHERE mode IS NULL")
        op.execute("UPDATE normalization_dream_runs SET trigger = 'legacy' WHERE trigger IS NULL")
        op.execute("UPDATE normalization_dream_runs SET options = '{}' WHERE options IS NULL")
        op.execute("UPDATE normalization_dream_runs SET manifest = report WHERE manifest IS NULL")
        op.execute("UPDATE normalization_dream_runs SET metrics = '{}' WHERE metrics IS NULL")
        op.execute("UPDATE normalization_dream_runs SET trace_path = '' WHERE trace_path IS NULL")
        op.execute("UPDATE normalization_dream_runs SET status = 'succeeded' WHERE status IN ('passed', 'ok')")
        op.execute(
            "UPDATE normalization_dream_runs SET finished_at = created_at "
            "WHERE finished_at IS NULL AND status IN ('succeeded', 'failed', 'dead_letter', 'interrupted')"
        )
        op.execute(
            "UPDATE normalization_dream_runs SET lease_owner = 'legacy:' || CAST(id AS TEXT), "
            "lease_expires_at = created_at WHERE status IN ('pending', 'running') AND lease_owner IS NULL"
        )
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_normalization_dream_runs_uuid ON normalization_dream_runs (dream_run_id)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_normalization_dream_runs_task ON normalization_dream_runs (task_key, mode, created_at)")
    Base.metadata.tables["normalization_dream_artifacts"].create(bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.tables["normalization_dream_artifacts"].drop(bind, checkfirst=True)
    op.execute("DROP INDEX IF EXISTS ix_normalization_dream_runs_task")
    op.execute("DROP INDEX IF EXISTS uq_normalization_dream_runs_uuid")
    if not inspect(bind).has_table("normalization_dream_runs"):
        return
    op.execute("UPDATE normalization_dream_runs SET status = 'passed' WHERE status = 'succeeded'")
    existing = {column["name"] for column in inspect(bind).get_columns("normalization_dream_runs")}
    with op.batch_alter_table("normalization_dream_runs") as batch:
        for name in reversed(tuple(_NEW_COLUMNS)):
            if name in existing:
                batch.drop_column(name)
