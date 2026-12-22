"""Make taxonomy findings unique per analysis run, preserving repeated analysis history."""

from alembic import op
import sqlalchemy as sa

from taxonomy_agent.storage.models import Base


revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

LEGACY = "taxonomy_analysis_findings_legacy"
COLUMNS = (
    "analysis_id",
    "finding_id",
    "category",
    "problem",
    "minimal_change",
    "required_tests",
    "affected_packages",
    "confidence",
    "evidence",
    "created_at",
)


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_taxonomy_analysis_findings_run_identity")
    op.execute("DROP INDEX IF EXISTS ix_taxonomy_analysis_findings_analysis_id")
    op.rename_table("taxonomy_analysis_findings", LEGACY)
    Base.metadata.tables["taxonomy_analysis_findings"].create(op.get_bind(), checkfirst=True)
    op.execute(
        "INSERT INTO taxonomy_analysis_findings "
        f"({', '.join(COLUMNS)}) SELECT {', '.join(COLUMNS)} FROM {LEGACY}"
    )
    op.drop_table(LEGACY)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_taxonomy_analysis_findings_run_identity")
    op.execute("DROP INDEX IF EXISTS ix_taxonomy_analysis_findings_analysis_id")
    op.rename_table("taxonomy_analysis_findings", LEGACY)
    op.create_table(
        "taxonomy_analysis_findings",
        sa.Column("finding_id", sa.String(), primary_key=True),
        sa.Column("analysis_id", sa.String(), nullable=False, index=True),
        sa.Column("category", sa.String(), nullable=False),
        sa.Column("problem", sa.Text(), nullable=False),
        sa.Column("minimal_change", sa.Text(), nullable=False),
        sa.Column("required_tests", sa.JSON(), nullable=False),
        sa.Column("affected_packages", sa.JSON(), nullable=False),
        sa.Column("confidence", sa.String(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
    )
    op.execute(
        "INSERT INTO taxonomy_analysis_findings "
        f"({', '.join(COLUMNS)}) SELECT {', '.join(COLUMNS)} FROM {LEGACY} "
        "WHERE id IN (SELECT MAX(id) FROM taxonomy_analysis_findings_legacy GROUP BY finding_id)"
    )
    op.drop_table(LEGACY)
