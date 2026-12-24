"""Isolated Vector → VictoriaLogs ingestion, project isolation and UI smoke."""

import json
import os
from pathlib import Path
import shlex
import subprocess
import time
from uuid import uuid4

import httpx


ROOT = Path(__file__).resolve().parents[3]
RUN_ID = uuid4().hex[:8]
PROJECT = f"log-runtime-logs-smoke-{RUN_ID}"
REPORT = ROOT / "src" / "runtime_gateway" / "tmp" / f"logs_docker-{RUN_ID}.report.json"


def compose(environment: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "compose", "--profile", "logs", "-p", PROJECT, *args],
        cwd=ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=True,
    )


def query(port: str, expression: str) -> list[dict]:
    response = httpx.post(
        f"http://127.0.0.1:{port}/select/logsql/query",
        data={"query": expression, "limit": "100"},
        timeout=10,
    )
    response.raise_for_status()
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]


def start_emitter(project_label: str, marker: str, role: str) -> str:
    name = f"{PROJECT}-{role}"
    event = {
        "event": "normalization_http_request",
        "runtime_run_id": marker,
        "method": "POST",
        "path": "/v1/normalize",
        "outcome": "response",
        "status_code": 200,
    }
    payload = json.dumps(event)
    command = f"printf '%s\\n' {shlex.quote(payload)}; sleep 120"
    subprocess.run(
        [
            "docker", "run", "-d", "--name", name,
            "--label", f"com.docker.compose.project={project_label}",
            "--label", "com.docker.compose.service=normalization",
            "postgres:16-alpine", "sh", "-c", command,
        ],
        text=True,
        capture_output=True,
        check=True,
    )
    return name


def main() -> None:
    environment = dict(os.environ)
    environment.update({
        "PARSER_TARGET_MODE": "native",
        "NORMALIZATION_MODE": "native",
        "TAXONOMY_MODE": "factory",
        "TAXONOMY_TARGET_MODE": "native",
        "TAXONOMY_REFERENCE": "",
        "AGENT_ENV_FILE": "./src/runtime_gateway/tmp/missing-smoke.env",
        "VICTORIALOGS_PUBLISH_PORT": "0",
        "VECTOR_LOG": "info",
    })
    marker = uuid4().hex
    unrelated_marker = uuid4().hex
    emitters: list[str] = []
    report = {"compose_project": PROJECT, "runtime_run_id": marker}
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    try:
        compose(environment, "up", "-d", "--wait", "victorialogs", "vector")
        address = compose(environment, "port", "victorialogs", "9428").stdout.strip()
        port = address.rsplit(":", 1)[1]
        emitters.append(start_emitter(PROJECT, marker, "current"))
        emitters.append(start_emitter("log-runtime-unrelated-logs-smoke", unrelated_marker, "unrelated"))

        expression = f'{{compose_project="{PROJECT}"}} AND runtime_run_id:={marker}'
        deadline = time.monotonic() + 45
        events: list[dict] = []
        while time.monotonic() < deadline:
            events = query(port, expression)
            if any(item.get("event") == "normalization_http_request" for item in events):
                break
            time.sleep(1)
        unrelated = query(port, f"_time:1h AND runtime_run_id:={unrelated_marker}")
        ui = httpx.get(f"http://127.0.0.1:{port}/select/vmui/", timeout=10)
        report.update({
            "ok": bool(events) and not unrelated and ui.status_code == 200,
            "matched_events": len(events),
            "unrelated_events": len(unrelated),
            "ui_status": ui.status_code,
            "query": expression,
            "services": sorted({item.get("service", "") for item in events}),
            "victorialogs_port": port,
        })
        assert report["ok"], report
        assert report["services"] == ["normalization"], report
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    except Exception as error:
        report.update({"ok": False, "exception_type": type(error).__name__})
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        try:
            logs = compose(environment, "logs", "--no-color", "vector", "victorialogs")
            REPORT.with_suffix(".docker.log").write_text(logs.stdout + logs.stderr, encoding="utf-8")
        except Exception as log_error:
            print(f"Could not preserve collector logs: {type(log_error).__name__}")
        raise
    finally:
        for name in emitters:
            subprocess.run(["docker", "rm", "-f", name], text=True, capture_output=True)
        compose(environment, "down", "--remove-orphans")


if __name__ == "__main__":
    main()
