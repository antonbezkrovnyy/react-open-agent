"""Compose project lifecycle for authoring runs (per-run projects, resolved ports).

Authoring-прогоны обязаны идти в отдельных compose-проектах/БД (не `parser_test`).
Модуль только вызывает публичный `docker compose` CLI: уникальное имя проекта,
порты через `docker compose port`, ожидание `/health/ready`. Внутренности агентов
не импортируются.
"""

from __future__ import annotations

import asyncio
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx


@dataclass
class StackUrls:
    parser: str
    normalization: str
    taxonomy: str


class StackLauncher:
    """One compose project per run; ports resolved dynamically, never fixed."""

    def __init__(
        self,
        project: str,
        compose_dir: Path,
        compose_files: tuple[str, ...] = ("compose.yaml",),
        env: dict[str, str] | None = None,
    ):
        self.project = project
        self.compose_dir = compose_dir
        self.compose_files = compose_files
        self.env = env

    def _base_command(self) -> list[str]:
        command = ["docker", "compose", "-p", self.project]
        for file in self.compose_files:
            command.extend(["-f", file])
        return command

    def _run(self, *arguments: str, timeout: float = 600) -> str:
        completed = subprocess.run(
            [*self._base_command(), *arguments],
            cwd=self.compose_dir,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(
                f"docker compose {' '.join(arguments)} failed: {completed.stderr.strip()[:500]}",
            )
        return completed.stdout.strip()

    def up(self) -> StackUrls:
        """Start the project and resolve published loopback ports for the three agents."""
        self._run("up", "-d", "--wait")
        return StackUrls(
            parser=self._port("parser", 8800),
            normalization=self._port("normalization", 8801),
            taxonomy=self._port("taxonomy", 8802),
        )

    def _port(self, service: str, container_port: int) -> str:
        output = self._run("port", service, str(container_port))
        host, _, port = output.rpartition(":")
        if not host or not port:
            raise RuntimeError(f"docker compose port {service} returned {output!r}")
        return f"http://{host}:{port}"

    def down(self, *, volumes: bool = False) -> None:
        arguments = ["down", "--remove-orphans"]
        if volumes:
            arguments.append("-v")
        self._run(*arguments, timeout=900)

    async def wait_ready(self, urls: StackUrls, timeout_seconds: float = 300) -> dict[str, Any]:
        """Poll each agent readiness endpoint; returns the first honest failure if any."""
        deadline = asyncio.get_running_loop().time() + timeout_seconds
        targets = {"parser": urls.parser, "normalization": urls.normalization, "taxonomy": urls.taxonomy}
        last_errors: dict[str, str] = {}
        while asyncio.get_running_loop().time() < deadline:
            last_errors = {}
            for name, base in targets.items():
                try:
                    async with httpx.AsyncClient(timeout=5) as client:
                        response = await client.get(f"{base}/health/ready")
                    if response.status_code == 200:
                        continue
                    last_errors[name] = f"health {response.status_code}"
                except httpx.HTTPError as error:
                    last_errors[name] = type(error).__name__
            if not last_errors:
                return {"ok": True}
            await asyncio.sleep(3)
        return {"ok": False, "not_ready": last_errors}
