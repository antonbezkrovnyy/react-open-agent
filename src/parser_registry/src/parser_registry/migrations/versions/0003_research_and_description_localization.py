from alembic import op

from parser_registry.storage.models import Base


revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE parser_research ADD COLUMN IF NOT EXISTS response_ru JSONB")
    op.execute("ALTER TABLE parser_research ADD COLUMN IF NOT EXISTS report_ru JSONB")
    Base.metadata.tables["parser_localized_descriptions"].create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    Base.metadata.tables["parser_localized_descriptions"].drop(op.get_bind(), checkfirst=True)
    op.drop_column("parser_research", "report_ru")
    op.drop_column("parser_research", "response_ru")
