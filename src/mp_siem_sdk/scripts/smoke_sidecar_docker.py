"""Build and verify one shared sidecar through direct, per-agent, concurrent and restart smokes."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[3]
RUN_ID = uuid.uuid4().hex[:8]
PROJECT = f"mp-sdk-sidecar-smoke-{RUN_ID}"
REPORT_DIR = ROOT / "src" / "mp_siem_sdk" / "tmp" / f"sidecar-smoke-{RUN_ID}"
COMPOSE = ["docker", "compose", "-p", PROJECT, "-f", "compose.yaml", "-f", "compose.mp.yaml"]


def compose(environment: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*COMPOSE, *args],
        cwd=ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )


def checked(environment: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    print(f"[{datetime.now(timezone.utc).isoformat()}] RUN {' '.join(args)}", flush=True)
    completed = compose(environment, *args)
    if completed.stdout:
        print(completed.stdout, end="", flush=True)
    if completed.stderr:
        print(completed.stderr, end="", file=sys.stderr, flush=True)
    print(f"[{datetime.now(timezone.utc).isoformat()}] EXIT {' '.join(args)}: {completed.returncode}", flush=True)
    if completed.returncode:
        raise RuntimeError(f"Command failed: {' '.join(args)}")
    return completed


def invoke(environment: dict[str, str], service: str, agent: str | None = None) -> dict:
    script = "smoke_agent_remote.py" if agent else "smoke_linux_official_sdk.py"
    arguments = [agent] if agent else []
    print(f"[{datetime.now(timezone.utc).isoformat()}] INVOKE {service}/{agent or 'direct'}", flush=True)
    completed = compose(
        environment,
        "run",
        "--rm",
        "--no-deps",
        service,
        "python",
        f"/app/mp_siem_sdk/scripts/{script}",
        *arguments,
    )
    if completed.stdout:
        print(completed.stdout, end="", flush=True)
    if completed.stderr:
        print(completed.stderr, end="", file=sys.stderr, flush=True)
    print(f"[{datetime.now(timezone.utc).isoformat()}] EXIT {service}/{agent or 'direct'}: {completed.returncode}", flush=True)
    output = {
        "service": service,
        "agent": agent,
        "returncode": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
    }
    try:
        output["report"] = json.loads(completed.stdout)
    except json.JSONDecodeError:
        output["report"] = None
    return output


def save(name: str, payload: object) -> None:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def assert_invocation(result: dict) -> None:
    report = result.get("report") or {}
    validation = report.get("validation") or {}
    assert result["returncode"] == 0, result
    assert validation.get("ok") and validation.get("graph_ok") and validation.get("replay_ok"), result
    assert [case["status"] for case in validation["cases"]] == ["normalized", "rejected", "rejected"], result
    assert all(case["ok"] for case in validation["cases"]), result


def main() -> None:
    environment = dict(os.environ)
    distribution = environment.get("MP_SIEM_SDK_DIST_HOST_DIR")
    assert distribution, "Set MP_SIEM_SDK_DIST_HOST_DIR to the official SDK archive directory"
    archive = Path(distribution) / "PTSIEMSDK_GUI.5.2.4.1483-28.0.tar.gz"
    assert archive.is_file(), archive
    environment.update({
        "PARSER_TARGET_MODE": "mp",
        "NORMALIZATION_MODE": "mp",
        "TAXONOMY_MODE": "mp",
        "TAXONOMY_TARGET_MODE": "mp",
        "TAXONOMY_REFERENCE": "mp_siem_28.0",
        "RUNTIME_API_BEARER_TOKEN": "",
        "RUNTIME_UPSTREAM_BEARER_TOKEN": "",
        "RUNTIME_DATABASE_URL": "",
        "RUNTIME_POSTGRES_PUBLISH_PORT": "0",
        "RUNTIME_SEARXNG_PUBLISH_PORT": "0",
        "PARSER_API_PUBLISH_PORT": "0",
        "NORMALIZATION_API_PUBLISH_PORT": "0",
        "TAXONOMY_API_PUBLISH_PORT": "0",
        "RUNTIME_API_PUBLISH_PORT": "0",
        "CLICKHOUSE_HTTP_PUBLISH_PORT": "0",
        "SEAWEEDFS_S3_PUBLISH_PORT": "0",
        "POLARIS_API_PUBLISH_PORT": "0",
        "POLARIS_MANAGEMENT_PUBLISH_PORT": "0",
        "LOGICORE_EXPORT_API_PUBLISH_PORT": "0",
    })
    results: dict[str, object] = {"run_id": RUN_ID, "project": PROJECT, "ok": False}
    try:
        if environment.get("MP_SIEM_SDK_SMOKE_SKIP_BUILD") != "1":
            checked(environment, "build", "mp-siem-sdk", "parser", "normalization", "taxonomy")
        checked(environment, "up", "-d", "--wait", "postgres", "mp-siem-sdk")

        direct = invoke(environment, "taxonomy")
        save("direct.json", direct)
        assert_invocation(direct)
        results["direct"] = True

        agents = {}
        for service in ("parser", "normalization", "taxonomy"):
            result = invoke(environment, service, service)
            save(f"agent-{service}.json", result)
            assert_invocation(result)
            agents[service] = True
        results["agents"] = agents

        with ThreadPoolExecutor(max_workers=3) as executor:
            concurrent = list(executor.map(lambda _: invoke(environment, "taxonomy"), range(3)))
        save("concurrent.json", concurrent)
        for result in concurrent:
            assert_invocation(result)
        results["concurrent_clients"] = 3

        checked(environment, "restart", "mp-siem-sdk")
        checked(environment, "up", "-d", "--wait", "mp-siem-sdk")
        restarted = invoke(environment, "taxonomy")
        save("after-restart.json", restarted)
        assert_invocation(restarted)
        results["after_restart"] = True
        results["ok"] = True
        save("summary.json", results)
        print(json.dumps(results, ensure_ascii=False, indent=2))
    except Exception as error:
        results["error"] = f"{type(error).__name__}: {error}"
        logs = compose(environment, "logs", "--no-color")
        save("summary.json", results)
        save("docker.log", {"stdout": logs.stdout, "stderr": logs.stderr})
        raise
    finally:
        compose(environment, "down", "--remove-orphans")


if __name__ == "__main__":
    main()
