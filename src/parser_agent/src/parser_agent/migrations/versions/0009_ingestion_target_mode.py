"""Separate native and MP ingestion identities on a shared registry database."""

from alembic import op
from sqlalchemy import text


revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE parser_ingestion_outbox "
        "ADD COLUMN IF NOT EXISTS target_mode VARCHAR DEFAULT 'native' NOT NULL"
    )
    op.alter_column("parser_ingestion_outbox", "target_mode", server_default=None)


def downgrade() -> None:
    non_native = op.get_bind().execute(text(
        "SELECT ingestion_id FROM parser_ingestion_outbox WHERE target_mode <> 'native' LIMIT 1"
    )).first()
    if non_native is not None:
        raise RuntimeError("ingestion_downgrade_non_native_rows")
    op.execute("ALTER TABLE parser_ingestion_outbox DROP COLUMN IF EXISTS target_mode")
