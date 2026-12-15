from alembic import op


revision = "0004"
down_revision = "c223971305aa"
branch_labels = None
depends_on = None


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgresql():
        # SQLite: таблица создаётся из актуальной модели в 0002, ALTER PK не нужен
        return
    op.drop_constraint("normalization_semantic_embeddings_pkey", "normalization_semantic_embeddings", type_="primary")
    op.create_primary_key(
        "normalization_semantic_embeddings_pkey",
        "normalization_semantic_embeddings",
        ["entity_kind", "entity_id", "model_name"],
    )


def downgrade() -> None:
    if not _is_postgresql():
        return
    op.drop_constraint("normalization_semantic_embeddings_pkey", "normalization_semantic_embeddings", type_="primary")
    op.create_primary_key(
        "normalization_semantic_embeddings_pkey",
        "normalization_semantic_embeddings",
        ["entity_kind", "entity_id"],
    )
