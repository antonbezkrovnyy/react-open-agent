"""StackLauncher: команда docker compose, разрешение портов, ожидание readiness."""

import subprocess
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest

from pipeline_runner.stack import StackLauncher


class FakeCompleted:
    def __init__(self, stdout: str = "", returncode: int = 0, stderr: str = ""):
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr


@dataclass
class Urls:
    parser: str
    normalization: str
    taxonomy: str


def test_up_runs_compose_with_project_and_resolves_ports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    launcher = StackLauncher("smoke-abc", tmp_path, compose_files=("compose.yaml",))
    commands: list[list[str]] = []
    ports = {"parser": "51000", "normalization": "51001", "taxonomy": "51002"}

    def fake_run(command, **kwargs):
        commands.append(command)
        if "port" in command:
            service = command[command.index("port") + 1]
            return FakeCompleted(stdout=f"127.0.0.1:{ports[service]}")
        return FakeCompleted(stdout="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    urls = launcher.up()
    assert commands[0][:4] == ["docker", "compose", "-p", "smoke-abc"]
    assert "up" in commands[0] and "-d" in commands[0]
    assert urls.parser == "http://127.0.0.1:51000"
    assert urls.normalization == "http://127.0.0.1:51001"
    assert urls.taxonomy == "http://127.0.0.1:51002"


def test_failed_compose_raises_with_stderr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    launcher = StackLauncher("smoke-abc", tmp_path)

    def fake_run(command, **kwargs):
        return FakeCompleted(returncode=1, stderr="port already allocated")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(RuntimeError, match="port already allocated"):
        launcher.up()


async def test_wait_ready_reports_success_and_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    launcher = StackLauncher("smoke-abc", tmp_path)
    urls = Urls(parser="http://a", normalization="http://a", taxonomy="http://a")

    class FakeResponse:
        def __init__(self, status_code: int):
            self.status_code = status_code

    statuses = {"http://a": 200}

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        async def get(self, url: str):
            return FakeResponse(statuses.get(url.removesuffix("/health/ready"), 404))

    monkeypatch.setattr(httpx, "AsyncClient", FakeAsyncClient)
    ready = await launcher.wait_ready(urls, timeout_seconds=1)
    assert ready == {"ok": True}

    statuses["http://a"] = 503
    not_ready = await launcher.wait_ready(urls, timeout_seconds=0.1)
    assert not_ready["ok"] is False
    assert not_ready["not_ready"] == {"parser": "health 503", "normalization": "health 503", "taxonomy": "health 503"}
