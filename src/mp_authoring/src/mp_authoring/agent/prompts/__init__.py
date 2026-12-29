"""Prompt assembly for the one-agent MP contour."""

from __future__ import annotations

from importlib import resources


def system_prompt() -> str:
    return (resources.files("mp_authoring.agent.prompts") / "system_mp.md").read_text(encoding="utf-8")
