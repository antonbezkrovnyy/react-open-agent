"""Run the taxonomy-owned Alembic migration chain."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import Engine


def migrate(target: Engine, revision: str = "head") -> None:
    """Upgrade or downgrade using only taxonomy_alembic_version."""
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "migrations"))
    config.set_main_option("version_table", "taxonomy_alembic_version")
    with target.begin() as connection:
        config.attributes["connection"] = connection
        if revision == "base":
            command.downgrade(config, revision)
        else:
            command.upgrade(config, revision)
