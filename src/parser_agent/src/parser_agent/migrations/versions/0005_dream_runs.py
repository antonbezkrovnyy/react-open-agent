from alembic import op

from parser_agent.storage.models import Base


revision = "0005"
down_revision = "053bac7585d3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.tables["parser_dream_runs"].create(op.get_bind(), checkfirst=True)
    Base.metadata.tables["parser_dream_artifacts"].create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    Base.metadata.tables["parser_dream_artifacts"].drop(op.get_bind(), checkfirst=True)
    Base.metadata.tables["parser_dream_runs"].drop(op.get_bind(), checkfirst=True)
