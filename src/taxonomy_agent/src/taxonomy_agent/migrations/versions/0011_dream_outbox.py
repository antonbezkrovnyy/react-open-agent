"""Durable taxonomy Dream runs, artifacts and typed ingestion outbox."""

from alembic import op

from taxonomy_agent.storage.models import Base

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


TABLES = (
    "taxonomy_dream_runs",
    "taxonomy_dream_artifacts",
    "taxonomy_ingestion_outbox",
)


def upgrade() -> None:
    """Create only the three tables consumed by the Taxonomy maintenance workers."""
    bind = op.get_bind()
    for table in TABLES:
        Base.metadata.tables[table].create(bind, checkfirst=True)


def downgrade() -> None:
    """Drop this phase's owned tables in dependency-independent reverse order."""
    bind = op.get_bind()
    for table in reversed(TABLES):
        Base.metadata.tables[table].drop(bind, checkfirst=True)
