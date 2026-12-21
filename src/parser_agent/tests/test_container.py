"""Standalone container topology and environment example completeness."""

from pathlib import Path

import yaml

from parser_agent.config import Settings


ROOT = Path(__file__).resolve().parents[1]


def test_compose_is_parser_scoped_and_loopback_by_default():
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))
    assert compose["name"] == "parser-agent"
    assert {"postgres", "searxng", "api", "cli", "ingestion", "dream"} == set(compose["services"])
    assert compose["services"]["api"]["build"] == {"context": "..", "dockerfile": "parser_agent/Dockerfile"}
    assert compose["services"]["cli"]["profiles"] == ["cli"]
    assert compose["services"]["cli"]["command"] == []
    assert compose["services"]["ingestion"]["profiles"] == ["workers"]
    assert compose["services"]["dream"]["profiles"] == ["dream"]
    for worker in ("ingestion", "dream"):
        assert compose["services"][worker]["depends_on"]["api"]["condition"] == "service_healthy"
    for service in ("postgres", "searxng", "api"):
        published = compose["services"][service]["ports"]
        assert all(str(item).startswith("127.0.0.1:") for item in published)
    environment = compose["x-parser-common"]["environment"]
    assert environment["PARSER_TARGET_MODE"] == "${PARSER_TARGET_MODE:?Set PARSER_TARGET_MODE=native or mp}"
    assert set(compose["volumes"]) == {"parser-agent-data", "parser-agent-postgres"}


def test_image_does_not_copy_other_agents_or_coordinated_packages():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    for expected in ("agent_core", "mp_siem_sdk", "parser_agent"):
        assert f"COPY {expected} " in dockerfile
    for forbidden in ("normalization_agent", "taxonomy_agent", "rule_orchestration", "coordinated_workflow"):
        assert f"COPY {forbidden} " not in dockerfile
    assert "USER parser-agent" in dockerfile
    assert "--extra api" in dockerfile


def test_env_example_contains_every_typed_parser_setting():
    lines = (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    declared = {line.split("=", 1)[0].lstrip("#") for line in lines if "=" in line}
    settings_doc = (ROOT / "SETTINGS.md").read_text(encoding="utf-8")
    for alias in Settings._aliases():
        assert alias in declared
        assert f"`{alias}`" in settings_doc
