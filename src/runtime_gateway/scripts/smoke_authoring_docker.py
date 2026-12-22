"""Live empty-registry authoring smoke for one explicitly selected Cisco fixture.

Run from the repository root:
    uv run --project src/coordinated_workflow python src/runtime_gateway/scripts/smoke_authoring_docker.py

Uses real LLM credentials from src/parser_agent/.env inside agent containers. A separate Compose
project and volumes are always used; existing user registries are never seeded or reset.
"""

import json
import os
from pathlib import Path
import subprocess

import httpx


ROOT = Path(__file__).resolve().parents[3]
PROJECT = "log-runtime-authoring-smoke"
REPORT = ROOT / "src" / "runtime_gateway" / "tmp" / "authoring_docker_smoke.report.json"
LOGS = ROOT / "src" / "runtime_gateway" / "tmp" / "authoring_docker_smoke.log"


def compose(environment: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "compose", "-p", PROJECT, *args],
        cwd=ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=True,
    )


def address(environment: dict[str, str], service: str, port: int) -> str:
    value = compose(environment, "port", service, str(port)).stdout.strip()
    if not value:
        raise RuntimeError(f"No published port for {service}:{port}")
    host, separator, published = value.rpartition(":")
    if not separator:
        raise RuntimeError(f"Invalid published address for {service}: {value}")
    return f"http://{host}:{published}"


def main() -> None:
    environment = dict(os.environ)
    environment.update({
        "PARSER_TARGET_MODE": "native",
        "TAXONOMY_REFERENCE": "mp_siem_28.0",
        "PARSER_API_PUBLISH_PORT": "0",
        "NORMALIZATION_API_PUBLISH_PORT": "0",
        "TAXONOMY_API_PUBLISH_PORT": "0",
        "RUNTIME_API_PUBLISH_PORT": "0",
        "RUNTIME_POSTGRES_PUBLISH_PORT": "0",
        "RUNTIME_SEARXNG_PUBLISH_PORT": "0",
        "RUNTIME_DATABASE_URL": "",
        "RUNTIME_API_BEARER_TOKEN": "",
        "RUNTIME_UPSTREAM_BEARER_TOKEN": "",
    })
    fixture = json.loads(
        (ROOT / "src" / "taxonomy_agent" / "tests" / "fixtures" / "cisco_first_hit.json").read_text(encoding="utf-8"),
    )
    request = {
        "raw": fixture["raw"],
        "target": "event",
        "authoring": "auto",
        "context": {
            "timezone": "Europe/Moscow",
            "reference_time": "2023-02-12T13:00:30+03:00",
        },
    }
    try:
        compose(environment, "up", "-d", "--wait")
        compose(
            environment,
            "exec",
            "-T",
            "parser",
            "python",
            "-c",
            "import os; assert os.getenv('PARSER_AI_API_KEY'), 'PARSER_AI_API_KEY is required for live authoring'",
        )
        parser = address(environment, "parser", 8800)
        normalization = address(environment, "normalization", 8801)
        taxonomy = address(environment, "taxonomy", 8802)
        gateway = address(environment, "gateway", 8880)
        with httpx.Client(timeout=30) as client:
            parser_empty = client.get(f"{parser}/v1/registry/summary").json()
            normalization_empty = client.get(f"{normalization}/v1/registry/summary").json()
            taxonomy_empty = client.get(f"{taxonomy}/v1/registry/summary").json()
        assert parser_empty["parsers"] == 0, parser_empty
        assert normalization_empty["profiles"] == 0, normalization_empty
        assert taxonomy_empty["mappings"] == 0, taxonomy_empty

        with httpx.Client(timeout=httpx.Timeout(7200)) as client:
            authored_response = client.post(f"{gateway}/v1/process", json=request)
        authored = authored_response.json()
        if authored_response.status_code != 200 or not authored.get("ok"):
            REPORT.parent.mkdir(parents=True, exist_ok=True)
            REPORT.write_text(json.dumps(authored, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            raise AssertionError(json.dumps(authored, ensure_ascii=False, indent=2))
        stages = authored.get("authoring", {}).get("stages", [])
        assert [item["stage"] for item in stages] == ["parser", "normalization", "taxonomy"], stages
        assert all(item.get("open_feedback") == 0 for item in stages), stages
        assert authored["normalized"], authored
        assert authored["event"], authored
        assert all(authored["releases"][name] > 0 for name in ("parser", "normalization", "taxonomy"))

        replay_request = {**request, "authoring": "never"}
        with httpx.Client(timeout=60) as client:
            replay_response = client.post(f"{gateway}/v1/process", json=replay_request)
        replayed = replay_response.json()
        assert replay_response.status_code == 200, replay_response.text
        assert replayed["normalized"] == authored["normalized"]
        assert replayed["event"] == authored["event"]
        assert replayed["authoring"]["stages"] == []

        report = {
            "ok": True,
            "empty_before": {
                "parsers": parser_empty["parsers"],
                "profiles": normalization_empty["profiles"],
                "mappings": taxonomy_empty["mappings"],
            },
            "authoring_stages": stages,
            "normalized": authored["normalized"],
            "event": authored["event"],
            "releases": authored["releases"],
            "replay_without_authoring": True,
            "evidence": "existing_cisco_fixture_live_authoring",
        }
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    except Exception:
        logs = subprocess.run(
            ["docker", "compose", "-p", PROJECT, "logs", "--no-color"],
            cwd=ROOT,
            env=environment,
            text=True,
            capture_output=True,
            check=False,
        )
        LOGS.parent.mkdir(parents=True, exist_ok=True)
        LOGS.write_text(logs.stdout + logs.stderr, encoding="utf-8")
        raise
    finally:
        compose(environment, "down", "-v", "--remove-orphans")


if __name__ == "__main__":
    main()
