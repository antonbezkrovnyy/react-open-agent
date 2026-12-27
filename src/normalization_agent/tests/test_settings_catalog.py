"""Catalog completeness: каждый alias Settings задокументирован в .env.example и SETTINGS.md."""

import re
from pathlib import Path

from agent_core.settings import settings_aliases
from normalization_agent.config import Settings

PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def test_env_example_and_settings_md_cover_every_alias():
    env_example = (PACKAGE_ROOT / ".env.example").read_text(encoding="utf-8")
    settings_md = (PACKAGE_ROOT / "SETTINGS.md").read_text(encoding="utf-8")
    missing_env = [
        alias for alias in settings_aliases(Settings)
        if not re.search(rf"^{alias}=", env_example, re.MULTILINE)
    ]
    missing_md = [alias for alias in settings_aliases(Settings) if f"`{alias}`" not in settings_md]
    assert not missing_env, f".env.example misses: {missing_env}"
    assert not missing_md, f"SETTINGS.md misses: {missing_md}"
