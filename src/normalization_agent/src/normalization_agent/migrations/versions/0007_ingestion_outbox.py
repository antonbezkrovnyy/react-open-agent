"""Persistent normalization ingestion outbox."""
from alembic import op
from sqlalchemy import inspect
import sqlalchemy as sa

from normalization_agent.storage.models import Base

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    Base.metadata.tables["normalization_ingestion_outbox"].create(bind, checkfirst=True)
    # Also repairs databases that created 0007 before lease ownership was added.
    existing = {column["name"] for column in inspect(bind).get_columns("normalization_ingestion_outbox")}
    if "lease_owner" not in existing:
        op.add_column("normalization_ingestion_outbox", sa.Column("lease_owner", sa.String(), nullable=True))
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_normalization_ingestion_lease "
        "ON normalization_ingestion_outbox (status, lease_expires_at)"
    )


def downgrade() -> None:
    Base.metadata.tables["normalization_ingestion_outbox"].drop(op.get_bind(), checkfirst=True)
