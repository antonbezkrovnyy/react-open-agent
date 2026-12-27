"""Live empty-registry authoring smoke for one explicitly selected Cisco fixture.

Run from the repository root:
    uv run --project src/runtime_gateway python src/runtime_gateway/scripts/smoke_authoring_docker.py

Uses real credentials from the Git-ignored root .env.neuraldeep inside agent containers. A separate Compose
project and volumes are always used; existing user registries are never seeded or reset.
"""

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import time
import uuid
import zipfile

import httpx


ROOT = Path(__file__).resolve().parents[3]
# D7: unique per-run project/reports/logs; volumes are preserved (no down -v).
RUN_ID = uuid.uuid4().hex[:8]
PROJECT = f"log-runtime-authoring-smoke-{RUN_ID}"
REPORT = ROOT / "src" / "runtime_gateway" / "tmp" / f"authoring_docker_smoke-{RUN_ID}.report.json"
LOGS = ROOT / "src" / "runtime_gateway" / "tmp" / f"authoring_docker_smoke-{RUN_ID}.log"
FAILURE_EVIDENCE = ROOT / "src" / "runtime_gateway" / "tmp" / f"authoring_docker_smoke-{RUN_ID}.failure-evidence.json"


def compose(environment: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    command = [
        "docker", "compose", "--profile", "logs", "-p", PROJECT,
        "-f", "compose.yaml", "-f", "compose.mp.yaml", *args,
    ]
    print(f"[compose] {' '.join(command)}", flush=True)
    with subprocess.Popen(
        command,
        cwd=ROOT,
        env=environment,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    ) as process:
        lines = []
        assert process.stdout is not None
        for line in process.stdout:
            print(line, end="", flush=True)
            lines.append(line)
        returncode = process.wait()
    if returncode:
        raise subprocess.CalledProcessError(returncode, command, output="".join(lines))
    return subprocess.CompletedProcess(command, returncode, stdout="".join(lines), stderr="")


def address(environment: dict[str, str], service: str, port: int) -> str:
    value = compose(environment, "port", service, str(port)).stdout.strip()
    if not value:
        raise RuntimeError(f"No published port for {service}:{port}")
    host, separator, published = value.rpartition(":")
    if not separator:
        raise RuntimeError(f"Invalid published address for {service}: {value}")
    return f"http://{host}:{published}"


def verify_log_ingestion(environment: dict[str, str]) -> dict:
    """Prove that Vector exposes every MP service through this project's VictoriaLogs UI."""
    base_url = address(environment, "victorialogs", 9428)
    expected = ("parser", "normalization", "taxonomy", "gateway", "mp-siem-sdk", "logicore-export")
    matched: dict[str, dict] = {}
    deadline = time.monotonic() + 45
    with httpx.Client(timeout=10) as client:
        while time.monotonic() < deadline and len(matched) < len(expected):
            for service in expected:
                if service in matched:
                    continue
                response = client.post(
                    f"{base_url}/select/logsql/query",
                    data={
                        "query": f'{{compose_project="{PROJECT}"}} AND service:={service}',
                        "limit": "1",
                    },
                )
                response.raise_for_status()
                rows = [json.loads(line) for line in response.text.splitlines() if line.strip()]
                if rows and all(
                    row.get("compose_project") == PROJECT and row.get("service") == service for row in rows
                ):
                    matched[service] = rows[0]
            if len(matched) < len(expected):
                time.sleep(1)
        ui = client.get(f"{base_url}/select/vmui/")
    missing = sorted(set(expected).difference(matched))
    report = {
        "ok": not missing and ui.status_code == 200,
        "compose_project": PROJECT,
        "matched_services": sorted(matched),
        "missing_services": missing,
        "project_isolated": all(row.get("compose_project") == PROJECT for row in matched.values()),
        "ui_status": ui.status_code,
    }
    assert report["ok"] and report["project_isolated"], report
    return report


def collect_failure_evidence(agent_urls: dict[str, str], runtime_run_id: str | None) -> dict:
    evidence: dict = {"runtime_run_id": runtime_run_id, "feedback": {}, "traces": {}, "errors": {}}
    headers = {"X-Runtime-Run-Id": runtime_run_id} if runtime_run_id is not None else None
    for agent, base_url in agent_urls.items():
        try:
            with httpx.Client(timeout=60) as client:
                feedback = client.get(f"{base_url}/v1/feedback?status=open", headers=headers)
                feedback.raise_for_status()
                evidence["feedback"][agent] = feedback.json().get("items", [])
                if runtime_run_id is None:
                    continue
                listed = client.get(
                    f"{base_url}/v1/traces?runtime_run_id={runtime_run_id}&limit=100",
                    headers=headers,
                )
                listed.raise_for_status()
                traces = []
                for item in listed.json().get("items", []):
                    trace_id = item.get("trace_id")
                    if not isinstance(trace_id, str):
                        continue
                    detail = client.get(f"{base_url}/v1/traces/{trace_id}", headers=headers)
                    detail.raise_for_status()
                    traces.append(detail.json().get("trace"))
                evidence["traces"][agent] = traces
        except Exception as error:
            evidence["errors"][agent] = type(error).__name__
    return evidence


def main() -> None:
    for artifact in (REPORT, LOGS, FAILURE_EVIDENCE):
        artifact.unlink(missing_ok=True)
    environment = dict(os.environ)
    environment.update({
        "PARSER_TARGET_MODE": "mp",
        "NORMALIZATION_MODE": "mp",
        "TAXONOMY_MODE": "mp",
        "RUNTIME_TAXONOMY_MODE": "mp",
        "TAXONOMY_REFERENCE": "mp_siem_28.0",
        "TAXONOMY_TARGET_MODE": "mp",
        "AGENT_ENV_FILE": os.getenv("AGENT_ENV_FILE", str(ROOT / ".env.neuraldeep")),
        "PARSER_API_PUBLISH_PORT": "0",
        "NORMALIZATION_API_PUBLISH_PORT": "0",
        "TAXONOMY_API_PUBLISH_PORT": "0",
        "RUNTIME_API_PUBLISH_PORT": "0",
        "RUNTIME_POSTGRES_PUBLISH_PORT": "0",
        "RUNTIME_SEARXNG_PUBLISH_PORT": "0",
        "CLICKHOUSE_HTTP_PUBLISH_PORT": "0",
        "SEAWEEDFS_S3_PUBLISH_PORT": "0",
        "POLARIS_API_PUBLISH_PORT": "0",
        "POLARIS_MANAGEMENT_PUBLISH_PORT": "0",
        "LOGICORE_EXPORT_API_PUBLISH_PORT": "0",
        "VICTORIALOGS_PUBLISH_PORT": "0",
        "VECTOR_LOG": "info",
        "RUNTIME_DATABASE_URL": "",
        "RUNTIME_API_BEARER_TOKEN": "",
        "RUNTIME_UPSTREAM_BEARER_TOKEN": "",
        "PARSER_AGENT_DEADLINE_SECONDS": "3600",
        "PARSER_AGENT_MAX_MODEL_CALLS": "160",
        "PARSER_AGENT_MAX_TOOL_CALLS": "400",
        "NORMALIZATION_AGENT_DEADLINE_SECONDS": "3600",
        "TAXONOMY_AGENT_DEADLINE_SECONDS": "3600",
        "PARSER_AI_TIMEOUT_SECONDS": "300",
        "PARSER_AI_MAX_RETRIES": "1",
        "RUNTIME_AUTHORING_TIMEOUT_SECONDS": "7200",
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
    agent_urls: dict[str, str] = {}
    authored: dict = {}
    try:
        compose(environment, "up", "-d", "--wait", "--build")
        compose(
            environment,
            "exec",
            "-T",
            "parser",
            "python",
            "-c",
            "import os; assert os.getenv('PARSER_AI_API_KEY'), 'PARSER_AI_API_KEY is required for live authoring'",
        )
        compose(
            environment,
            "exec",
            "-T",
            "taxonomy",
            "python",
            "-c",
            (
                "from mp_siem_sdk import MpRemoteConfig, config_from_env; "
                "c = config_from_env(); "
                "assert isinstance(c, MpRemoteConfig), type(c).__name__; "
                "assert c.profile == 'mp_siem_28.0', c.profile"
            ),
        )
        parser = address(environment, "parser", 8800)
        normalization = address(environment, "normalization", 8801)
        taxonomy = address(environment, "taxonomy", 8802)
        gateway = address(environment, "gateway", 8880)
        agent_urls = {"parser": parser, "normalization": normalization, "taxonomy": taxonomy}
        observability = verify_log_ingestion(environment)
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
            summary = {
                key: authored.get(key)
                for key in ("stage", "error", "runtime_run_id")
            }
            raise AssertionError(f"{summary}; full response: {REPORT}; evidence: {FAILURE_EVIDENCE}")
        stages = authored.get("authoring", {}).get("stages", [])
        assert [item["stage"] for item in stages] == ["parser", "normalization", "taxonomy"], stages
        assert all(item.get("open_feedback") == 0 for item in stages), stages
        assert authored["normalized"], authored
        assert authored["event"], authored
        assert all(authored["releases"][name] > 0 for name in ("parser", "normalization", "taxonomy"))
        runtime_run_id = authored["runtime_run_id"]
        artifact = authored.get("mp_artifact")
        assert artifact and artifact.get("artifact_id"), authored
        assert artifact.get("runtime_run_id") == runtime_run_id, artifact
        artifact_id = artifact["artifact_id"]
        with httpx.Client(timeout=60) as client:
            initial_evidence = client.get(f"{gateway}/v1/runs/{runtime_run_id}/evidence")
            formula_download = client.get(f"{gateway}/v1/mp-artifacts/{artifact_id}/formula.xp")
            graph_download = client.get(f"{gateway}/v1/mp-artifacts/{artifact_id}/formulas_graph.json")
            package_download = client.get(f"{gateway}/v1/mp-artifacts/{artifact_id}/package.zip")
        assert initial_evidence.status_code == 200, initial_evidence.text
        for downloaded in (formula_download, graph_download, package_download):
            assert downloaded.status_code == 200, downloaded.text
        assert hashlib.sha256(formula_download.content).hexdigest() == artifact["formula_sha256"]
        assert hashlib.sha256(graph_download.content).hexdigest() == artifact["graph_sha256"]
        with zipfile.ZipFile(io.BytesIO(package_download.content)) as package:
            assert {"formula.xp", "formulas_graph.json", "validation.json", "manifest.json"} <= set(package.namelist())
            assert package.read("formula.xp") == formula_download.content
            assert package.read("formulas_graph.json") == graph_download.content
            packaged_validation = json.loads(package.read("validation.json"))
        assert packaged_validation["ok"] is True
        assert packaged_validation["graph_ok"] is True
        assert packaged_validation["replay_ok"] is True
        assert packaged_validation["external_acceptance"] == "not_run"
        before = initial_evidence.json()["evidence"]
        trace_counts = {agent: len(item["traces"]) for agent, item in before.items()}
        assert all(count >= 1 for count in trace_counts.values()), trace_counts

        analysis = {}
        for agent, base_url in (("parser", parser), ("normalization", normalization), ("taxonomy", taxonomy)):
            with httpx.Client(timeout=600) as client:
                analyzed = client.post(
                    f"{base_url}/v1/analysis/run?force=true",
                    headers={"X-Runtime-Run-Id": runtime_run_id},
                )
            analysis[agent] = {"http": analyzed.status_code, "body": analyzed.json()}
            assert analyzed.status_code == 200, (agent, analyzed.text)
            assert analyzed.json()["ok"] is True, (agent, analyzed.text)
            assert analyzed.json()["run"]["status"] == "succeeded", (agent, analyzed.text)

        replay_request = {**request, "authoring": "never"}
        with httpx.Client(timeout=60) as client:
            replay_response = client.post(f"{gateway}/v1/process", json=replay_request)
        replayed = replay_response.json()
        assert replay_response.status_code == 200, replay_response.text
        assert replayed["normalized"] == authored["normalized"]
        assert replayed["event"] == authored["event"]
        assert replayed["authoring"]["stages"] == []
        assert replayed.get("mp_artifact", {}).get("artifact_id") == artifact_id

        compose(environment, "restart")
        compose(environment, "up", "-d", "--wait")
        # Windows publishes port 0 to a new host port after restart.
        gateway = address(environment, "gateway", 8880)
        observability_after_restart = verify_log_ingestion(environment)
        with httpx.Client(timeout=60) as client:
            stored = client.get(f"{gateway}/v1/runs/{runtime_run_id}")
            final_evidence = client.get(f"{gateway}/v1/runs/{runtime_run_id}/evidence")
            restarted_package = client.get(f"{gateway}/v1/mp-artifacts/{artifact_id}/package.zip")
        assert restarted_package.status_code == 200, restarted_package.text
        assert restarted_package.content == package_download.content
        assert stored.status_code == 200, stored.text
        assert stored.json()["run"]["status"] == "succeeded", stored.text
        assert final_evidence.status_code == 200, final_evidence.text
        final = final_evidence.json()["evidence"]
        analysis_counts = {agent: len(item["analysis_runs"]) for agent, item in final.items()}
        assert all(count >= 1 for count in analysis_counts.values()), analysis_counts
        for agent, item in final.items():
            for run in item["analysis_runs"]:
                assert run["runtime_run_id"] == runtime_run_id, (agent, run)

        report = {
            "ok": True,
            "empty_before": {
                "parsers": parser_empty["parsers"],
                "profiles": normalization_empty["profiles"],
                "mappings": taxonomy_empty["mappings"],
            },
            "authoring_stages": stages,
            "runtime_run_id": runtime_run_id,
            "trace_counts_before_analysis": trace_counts,
            "analysis_counts_after_restart": analysis_counts,
            "run_status_after_restart": stored.json()["run"]["status"],
            "normalized": authored["normalized"],
            "event": authored["event"],
            "releases": authored["releases"],
            "mp_artifact": artifact,
            "artifact_download_verified": True,
            "artifact_download_after_restart_verified": True,
            "replay_without_authoring": True,
            "observability": observability,
            "observability_after_restart": observability_after_restart,
            "evidence": "existing_cisco_fixture_live_authoring",
        }
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    except Exception as error:
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        if authored and not REPORT.exists():
            REPORT.write_text(json.dumps(authored, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        failure_evidence = collect_failure_evidence(agent_urls, authored.get("runtime_run_id"))
        FAILURE_EVIDENCE.write_text(json.dumps(failure_evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        logs = subprocess.run(
            [
                "docker", "compose", "--profile", "logs", "-p", PROJECT,
                "-f", "compose.yaml", "-f", "compose.mp.yaml", "logs", "--no-color",
            ],
            cwd=ROOT,
            env=environment,
            text=True,
            capture_output=True,
            check=False,
        )
        LOGS.parent.mkdir(parents=True, exist_ok=True)
        startup_output = (getattr(error, "stdout", "") or "") + (getattr(error, "stderr", "") or "")
        LOGS.write_text(startup_output + logs.stdout + logs.stderr, encoding="utf-8")
        raise
    finally:
        compose(environment, "down", "--remove-orphans")


if __name__ == "__main__":
    main()
