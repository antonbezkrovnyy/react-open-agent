from alembic import op

from normalization_agent.storage.models import Base


revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.tables["normalization_cases"].create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    Base.metadata.tables["normalization_cases"].drop(op.get_bind(), checkfirst=True)
