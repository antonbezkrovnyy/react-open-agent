from alembic import op

from normalization_agent.storage.models import Base


revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.tables["normalization_semantic_embeddings"].create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    Base.metadata.tables["normalization_semantic_embeddings"].drop(op.get_bind(), checkfirst=True)
