from alembic import op

from normalization_agent.storage.models import Base


revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


INITIAL_TABLES = (
    "normalization_metadata",
    "normalization_releases",
    "extraction_requirements",
    "normalization_drafts",
    "normalization_evidence",
    "normalization_research",
    "normalization_feedback",
    "normalization_dream_runs",
)


def upgrade() -> None:
    # Freeze history: current Base.metadata also contains tables introduced by later
    # revisions and must not back-propagate them into an empty-DB migration chain.
    for name in INITIAL_TABLES:
        Base.metadata.tables[name].create(op.get_bind(), checkfirst=True)
    op.execute(
        "INSERT INTO normalization_metadata (key, value) VALUES ('active_release', '0') "
        "ON CONFLICT (key) DO NOTHING"
    )
    op.execute(
        "INSERT INTO normalization_metadata (key, value) VALUES ('registry_format', 'normalization-v2') "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
    )


def downgrade() -> None:
    for name in reversed(INITIAL_TABLES):
        Base.metadata.tables[name].drop(op.get_bind(), checkfirst=True)
