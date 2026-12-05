from alembic import op
import sqlalchemy as sa


revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


TIMESTAMP_COLUMNS = {
    "parser_releases": ("created_at",),
    "parser_drafts": ("created_at", "updated_at"),
    "parser_feedback": ("created_at", "updated_at"),
    "parser_research": ("created_at",),
}


def upgrade() -> None:
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_parser_feedback_open_dedup "
        "ON parser_feedback (dedup_key) WHERE status = 'open'"
    )
    for table, columns in TIMESTAMP_COLUMNS.items():
        for column in columns:
            op.alter_column(
                table,
                column,
                existing_type=sa.String(),
                type_=sa.DateTime(timezone=True),
                postgresql_using=f"{column}::timestamptz",
            )


def downgrade() -> None:
    for table, columns in TIMESTAMP_COLUMNS.items():
        for column in columns:
            op.alter_column(
                table,
                column,
                existing_type=sa.DateTime(timezone=True),
                type_=sa.String(),
                postgresql_using=f"{column}::text",
            )
    op.execute("DROP INDEX IF EXISTS uq_parser_feedback_open_dedup")
