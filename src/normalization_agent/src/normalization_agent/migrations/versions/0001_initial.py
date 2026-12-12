from alembic import op

from normalization_agent.storage.models import Base


revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in Base.metadata.tables.values():
        if table.name != "normalization_semantic_embeddings":
            table.create(op.get_bind(), checkfirst=True)
    op.execute(
        "INSERT INTO normalization_metadata (key, value) VALUES ('active_release', '0') "
        "ON CONFLICT (key) DO NOTHING"
    )
    op.execute(
        "INSERT INTO normalization_metadata (key, value) VALUES ('registry_format', 'normalization-v2') "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
    )


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind())
