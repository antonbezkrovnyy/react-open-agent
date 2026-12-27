"""Run the idempotent local Factory lake bootstrap and print only sanitized status."""

import json

from taxonomy_agent.config import Settings
from taxonomy_agent.services.factory_iceberg_bootstrap import FactoryLakeBootstrap
from taxonomy_agent.services.factory_iceberg_store import FactoryIcebergConfig


def main() -> None:
    """Create or verify the configured local lake without exposing credentials or internal endpoints."""
    settings = Settings.from_env()
    config = FactoryIcebergConfig.from_api_settings(settings)
    bootstrap = FactoryLakeBootstrap(config)
    try:
        print(json.dumps(bootstrap.ensure(), sort_keys=True))
    finally:
        bootstrap.close()


if __name__ == "__main__":
    main()
