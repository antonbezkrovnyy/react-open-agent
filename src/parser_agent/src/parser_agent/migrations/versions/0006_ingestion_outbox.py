from alembic import op

from parser_agent.storage.models import Base


revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.tables["parser_ingestion_outbox"].create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    Base.metadata.tables["parser_ingestion_outbox"].drop(op.get_bind(), checkfirst=True)
