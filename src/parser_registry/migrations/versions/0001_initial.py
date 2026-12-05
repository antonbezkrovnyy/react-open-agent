from alembic import op

from parser_registry.storage.models import Base


revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind())
    op.execute(
        "INSERT INTO parser_metadata (key, value) VALUES ('active_release', '0') "
        "ON CONFLICT (key) DO NOTHING"
    )
    op.execute(
        "INSERT INTO parser_metadata (key, value) VALUES ('registry_format', 'bricks-v1') "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
    )


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind())
