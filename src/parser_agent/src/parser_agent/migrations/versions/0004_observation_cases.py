from alembic import op

from parser_agent.storage.models import Base


revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.tables["parser_cases"].create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    Base.metadata.tables["parser_cases"].drop(op.get_bind(), checkfirst=True)
