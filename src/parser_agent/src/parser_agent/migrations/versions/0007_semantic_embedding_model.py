from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

from parser_agent.storage.models import JSON_VALUE


revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


_TABLE = "parser_semantic_embeddings"
_BACKUP_TABLE = "parser_semantic_embeddings_model_backup"
_PRIMARY_KEY = "parser_semantic_embeddings_pkey"


def _has_table(name: str) -> bool:
    return inspect(op.get_bind()).has_table(name)


def _create_backup() -> None:
    if _has_table(_BACKUP_TABLE):
        return
    op.create_table(
        _BACKUP_TABLE,
        sa.Column("entity_kind", sa.String(), nullable=False),
        sa.Column("entity_id", sa.String(), nullable=False),
        sa.Column("content_hash", sa.String(), nullable=False),
        sa.Column("model_name", sa.String(), nullable=False),
        sa.Column("vector", JSON_VALUE, nullable=False),
        sa.PrimaryKeyConstraint("entity_kind", "entity_id", "model_name"),
    )


def upgrade() -> None:
    op.drop_constraint(_PRIMARY_KEY, _TABLE, type_="primary")
    op.create_primary_key(_PRIMARY_KEY, _TABLE, ["entity_kind", "entity_id", "model_name"])
    if _has_table(_BACKUP_TABLE):
        # Downgrade parks additional model rows here so an A→B→A model switch is lossless.
        op.execute(
            f"INSERT INTO {_TABLE} (entity_kind, entity_id, content_hash, model_name, vector) "
            f"SELECT entity_kind, entity_id, content_hash, model_name, vector FROM {_BACKUP_TABLE} "
            "ON CONFLICT DO NOTHING"
        )
        op.drop_table(_BACKUP_TABLE)
    # Legacy model switches could leave state for vectors that a later model overwrote.
    op.execute("DELETE FROM parser_metadata WHERE key LIKE 'semantic_index:%'")


def downgrade() -> None:
    _create_backup()
    op.execute(f"DELETE FROM {_BACKUP_TABLE}")
    # Multiple model rows per entity cannot coexist under the legacy key; preserve them for re-upgrade.
    op.execute(
        f"INSERT INTO {_BACKUP_TABLE} (entity_kind, entity_id, content_hash, model_name, vector) "
        f"SELECT entity_kind, entity_id, content_hash, model_name, vector FROM {_TABLE} "
        "WHERE (entity_kind, entity_id, model_name) NOT IN ("
        f"SELECT entity_kind, entity_id, MIN(model_name) FROM {_TABLE} GROUP BY entity_kind, entity_id)"
    )
    op.execute(
        f"DELETE FROM {_TABLE} WHERE (entity_kind, entity_id, model_name) NOT IN ("
        f"SELECT entity_kind, entity_id, MIN(model_name) FROM {_TABLE} GROUP BY entity_kind, entity_id)"
    )
    op.drop_constraint(_PRIMARY_KEY, _TABLE, type_="primary")
    op.create_primary_key(_PRIMARY_KEY, _TABLE, ["entity_kind", "entity_id"])
    op.execute("DELETE FROM parser_metadata WHERE key LIKE 'semantic_index:%'")
