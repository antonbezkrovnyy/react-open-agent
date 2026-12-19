"""Safe official rcc/normalizer-cli orchestration with typed, non-importing reports."""

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from collections.abc import Callable, Sequence

from mp_siem_sdk.domain.models import (
    MpCaseResult,
    MpEvidenceCase,
    MpSiemSdkConfig,
    MpValidationReport,
)

ProcessRunner = Callable[..., subprocess.CompletedProcess[bytes]]
_STATS = {
    "normalized": re.compile(r"^Normalized:\s+([0-9]+) \([0-9]+(?:\.[0-9]+)?%\)\r?$", re.MULTILINE),
    "not_normalized": re.compile(r"^Not normalized:\s+([0-9]+) \([0-9]+(?:\.[0-9]+)?%\)\r?$", re.MULTILINE),
    "total": re.compile(r"^Total:\s+([0-9]+)\r?$", re.MULTILINE),
}


def _default_runner(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(*args, **kwargs)  # type: ignore[arg-type,return-value]


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _strict_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate_json_key:{key}")
        result[key] = value
    return result


def _decode(data: bytes | None) -> str:
    return (data or b"").decode("utf-8", errors="replace")


def _diagnostic_lines(output: str) -> list[str]:
    """Return bounded compiler output for direct recovery instead of blind formula bisection."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return [line[:1000] for line in lines[:100]]


def _statistics(stderr: bytes) -> dict[str, int]:
    text = _decode(stderr)
    values: dict[str, int] = {}
    for name, pattern in _STATS.items():
        matches = pattern.findall(text)
        if len(matches) != 1:
            raise ValueError("mp_sdk_invalid_output:statistics")
        values[name] = int(matches[0])
    if values["total"] != 1 or values["normalized"] + values["not_normalized"] != 1:
        raise ValueError("mp_sdk_invalid_output:statistics_total")
    return values


def _same(left: object, right: object) -> bool:
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_same(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_same(a, b) for a, b in zip(left, right, strict=True))
    return type(left) is type(right) and left == right


class MpSiemSdk:
    """Run official SDK processes with isolated files and stable result contracts."""

    def __init__(self, *, runner: ProcessRunner | None = None) -> None:
        self._runner = runner or _default_runner

    def validate(self, formula: str, evidence: Sequence[MpEvidenceCase], config: MpSiemSdkConfig) -> MpValidationReport:
        """Compile one formula and replay each evidence case independently."""
        formula_bytes = formula.encode("utf-8")
        formula_hash = hashlib.sha256(formula_bytes).hexdigest()
        errors: list[str] = []
        warnings: list[str] = []
        cases: list[MpCaseResult] = []
        graph_hash = ""
        try:
            self._check_config(config, evidence)
        except ValueError as error:
            return MpValidationReport(
                ok=False,
                graph_ok=False,
                replay_ok=False,
                errors=[str(error)],
                warnings=warnings,
                formula_sha256=formula_hash,
                cases=cases,
            )
        with tempfile.TemporaryDirectory(prefix="mp-siem-sdk-") as temporary:
            root = Path(temporary)
            formula_path = root / "formula.xp"
            graph_path = root / "formulas_graph.json"
            schema_path = root / "schema.json"
            appendix_path = root / "appendix.xp"
            formula_path.write_bytes(formula_bytes)
            schema_path.write_bytes(config.schema_file.read_bytes() if config.schema_file else b"{}")
            appendix_path.write_bytes(config.appendix.read_bytes() if config.appendix else b"")
            command = [
                os.fspath(config.rcc),
                "--lang=normalization",
                f"--taxonomy={config.taxonomy}",
                f"--schema={schema_path}",
                f"--formula-appendix={appendix_path}",
                os.fspath(formula_path),
                f"--output={graph_path}",
            ]
            if config.lib_path:
                command.append(f"--lib-path={config.lib_path}")
            env = os.environ.copy()
            if config.dotnet_root:
                env["DOTNET_ROOT"] = os.fspath(config.dotnet_root)
            try:
                compiled = self._runner(
                    command,
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=config.timeout_seconds,
                    check=False,
                    shell=False,
                    text=False,
                )
            except (OSError, subprocess.TimeoutExpired) as error:
                errors.append(f"mp_sdk_process_failed:{type(error).__name__}")
                return MpValidationReport(
                    ok=False,
                    graph_ok=False,
                    replay_ok=False,
                    errors=errors,
                    warnings=warnings,
                    formula_sha256=formula_hash,
                    cases=cases,
                )
            output = _decode(compiled.stdout) + _decode(compiled.stderr)
            warnings.extend(line.strip() for line in output.splitlines() if "warning" in line.casefold())
            if compiled.returncode != 0 or not graph_path.is_file():
                errors.append(f"mp_sdk_rcc_failed:{compiled.returncode}")
                return MpValidationReport(
                    ok=False,
                    graph_ok=False,
                    replay_ok=False,
                    errors=errors,
                    diagnostics=_diagnostic_lines(output),
                    warnings=warnings,
                    formula_sha256=formula_hash,
                    cases=cases,
                )
            graph_hash = _sha256(graph_path)
            automatic = self._automatic_fields(config.taxonomy)
            for evidence_case in evidence:
                result = self._replay_case(evidence_case, config, graph_path, root, automatic)
                cases.append(result)
        replay_ok = all(case.ok for case in cases)
        return MpValidationReport(
            ok=replay_ok,
            graph_ok=True,
            replay_ok=replay_ok,
            errors=errors if replay_ok else [case.error or "mp_sdk_case_failed" for case in cases if not case.ok],
            warnings=warnings,
            formula_sha256=formula_hash,
            graph_sha256=graph_hash,
            cases=cases,
        )

    @staticmethod
    def _check_config(config: MpSiemSdkConfig, evidence: Sequence[MpEvidenceCase]) -> None:
        for name, path in {
            "normalizer_cli": config.normalizer_cli,
            "rcc": config.rcc,
            "taxonomy": config.taxonomy,
            "knowledge_base": config.knowledge_base,
        }.items():
            if not path.exists():
                raise ValueError(f"mp_sdk_config_invalid:{name}:{path}")
        if not evidence:
            raise ValueError("mp_sdk_config_invalid:evidence_empty")
        for case in evidence:
            if "\n" in case.raw or "\r" in case.raw:
                raise ValueError(f"mp_sdk_config_invalid:multiline_raw:{case.case_id}")

    @staticmethod
    def _automatic_fields(taxonomy: Path) -> set[str]:
        data = json.loads(taxonomy.read_text(encoding="utf-8"))
        return {name for name, definition in data.items() if isinstance(definition, dict) and definition.get("auto") is True}

    def _replay_case(
        self,
        case: MpEvidenceCase,
        config: MpSiemSdkConfig,
        graph: Path,
        root: Path,
        automatic: set[str],
    ) -> MpCaseResult:
        case_dir = root / case.case_id
        case_dir.mkdir()
        raw_path = case_dir / "raw.txt"
        normalized_path = case_dir / "normalized.json"
        not_normalized_path = case_dir / "not-normalized.json"
        raw_path.write_bytes(case.raw.encode("utf-8") + b"\n")
        command = [
            os.fspath(config.normalizer_cli),
            "--raw",
            "--mime=text/plain",
            "--stat",
            f"--not-norm={not_normalized_path}",
            os.fspath(graph),
        ]
        try:
            with raw_path.open("rb") as stdin, normalized_path.open("xb") as stdout:
                completed = self._runner(
                    command,
                    stdin=stdin,
                    stdout=stdout,
                    stderr=subprocess.PIPE,
                    timeout=config.timeout_seconds,
                    check=False,
                    shell=False,
                    text=False,
                )
        except (OSError, subprocess.TimeoutExpired) as error:
            return MpCaseResult(case_id=case.case_id, ok=False, status="error", error=f"mp_sdk_process_failed:{type(error).__name__}")
        if completed.returncode != 0:
            return MpCaseResult(case_id=case.case_id, ok=False, status="error", error="mp_sdk_process_failed:returncode")
        try:
            statistics = _statistics(completed.stderr)
            if case.expect == "normalized":
                if statistics["normalized"] != 1:
                    return MpCaseResult(case_id=case.case_id, ok=False, status="rejected", error="mp_sdk_expected_normalized")
                actual = json.loads(normalized_path.read_text(encoding="utf-8"), object_pairs_hook=_strict_pairs)
                if not isinstance(actual, dict):
                    return MpCaseResult(case_id=case.case_id, ok=False, status="error", error="mp_sdk_invalid_output:event_shape")
                actual_nonautomatic = {key: value for key, value in actual.items() if key not in automatic}
                if case.expected_event is not None and not _same(actual_nonautomatic, case.expected_event):
                    return MpCaseResult(
                        case_id=case.case_id,
                        ok=False,
                        status="normalized",
                        expected_event=case.expected_event,
                        actual_event=actual_nonautomatic,
                        error="mp_sdk_event_mismatch",
                    )
                return MpCaseResult(
                    case_id=case.case_id,
                    ok=True,
                    status="normalized",
                    expected_event=case.expected_event,
                    actual_event=actual_nonautomatic,
                )
            if statistics["normalized"] == 1:
                return MpCaseResult(case_id=case.case_id, ok=False, status="normalized", error="mp_sdk_expected_rejection")
            if normalized_path.read_bytes().strip() or not not_normalized_path.is_file() or not not_normalized_path.read_bytes().strip():
                return MpCaseResult(case_id=case.case_id, ok=False, status="error", error="mp_sdk_invalid_output:rejection_artifact")
            return MpCaseResult(case_id=case.case_id, ok=True, status="rejected")
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
            return MpCaseResult(case_id=case.case_id, ok=False, status="error", error=f"mp_sdk_invalid_output:{error}")
