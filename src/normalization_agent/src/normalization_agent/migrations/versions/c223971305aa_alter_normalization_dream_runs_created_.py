"""alter normalization_dream_runs created_at to timestamptz

Revision ID: c223971305aa
Revises: 0003
"""
from alembic import op
from sqlalchemy import inspect
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = 'c223971305aa'
down_revision = '0003'
branch_labels = None
depends_on = None


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if _is_postgresql():
        op.alter_column(
            'normalization_dream_runs',
            'created_at',
            existing_type=sa.VARCHAR(),
            type_=sa.DateTime(timezone=True),
            existing_nullable=False,
            postgresql_using="created_at::timestamptz",
        )
        return
    # SQLite не поддерживает ALTER COLUMN — пересоздаём таблицу через batch.
    if not inspect(op.get_bind()).has_table("normalization_dream_runs"):
        return
    with op.batch_alter_table("normalization_dream_runs") as batch_op:
        batch_op.alter_column(
            'created_at',
            existing_type=sa.VARCHAR(),
            type_=sa.DateTime(timezone=True),
            existing_nullable=False,
        )


def downgrade() -> None:
    if _is_postgresql():
        op.alter_column(
            'normalization_dream_runs',
            'created_at',
            existing_type=sa.DateTime(timezone=True),
            type_=sa.VARCHAR(),
            existing_nullable=False,
        )
        return
    if not inspect(op.get_bind()).has_table("normalization_dream_runs"):
        return
    with op.batch_alter_table("normalization_dream_runs") as batch_op:
        batch_op.alter_column(
            'created_at',
            existing_type=sa.DateTime(timezone=True),
            type_=sa.VARCHAR(),
            existing_nullable=False,
        )
