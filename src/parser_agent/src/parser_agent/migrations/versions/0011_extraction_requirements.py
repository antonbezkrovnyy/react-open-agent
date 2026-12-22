"""Add parser-owned durable extraction requirements with protected closing."""

from alembic import op

from parser_agent.storage.models import Base


revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.tables["parser_extraction_requirements"].create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    op.drop_table("parser_extraction_requirements")
