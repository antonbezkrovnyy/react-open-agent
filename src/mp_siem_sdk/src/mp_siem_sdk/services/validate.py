"""Safe official rcc/normalizer-cli orchestration with typed, non-importing reports."""

from collections import OrderedDict
from collections.abc import Callable, Sequence
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
from typing import Literal

from mp_siem_sdk.domain.models import (
    MpCaseResult,
    MpCompileReport,
    MpEventDiff,
    MpEvidenceCase,
    MpGraphArtifact,
    MpObservedCase,
    MpReplayReport,
    MpSiemSdkConfig,
    MpValidationReport,
)

ProcessRunner = Callable[..., subprocess.CompletedProcess[bytes]]
CacheKey = tuple[object, ...]
_STATS = {
    "normalized": re.compile(r"^Normalized:\s+([0-9]+) \([0-9]+(?:\.[0-9]+)?%\)\r?$", re.MULTILINE),
    "not_normalized": re.compile(r"^Not normalized:\s+([0-9]+) \([0-9]+(?:\.[0-9]+)?%\)\r?$", re.MULTILINE),
    "total": re.compile(r"^Total:\s+([0-9]+)\r?$", re.MULTILINE),
}
_ZERO_WARNINGS = re.compile(r"\b(?:total\s+)?warnings\s*:\s*0\b", re.IGNORECASE)
_TRACE_SECTION = re.compile(r"^-+#([0-9]+)-+\r?$", re.MULTILINE)
_MAX_STDERR_CHARS = 20_000
_MAX_PROCESS_OUTPUT_BYTES = 80_000
_MAX_DIFFS = 100
_MAX_FINGERPRINT_FILES = 4096


def _bounded_output_bytes(data: bytes) -> bytes:
    if len(data) <= _MAX_PROCESS_OUTPUT_BYTES:
        return data
    half = _MAX_PROCESS_OUTPUT_BYTES // 2
    return data[:half] + b"\n[mp_sdk_process_output_truncated]\n" + data[-half:]


def _read_process_stream(stream, result: dict[str, bytes], name: str) -> None:
    """Drain a live pipe while retaining only bounded head and tail bytes."""
    head = bytearray()
    tail = bytearray()
    total = 0
    half = _MAX_PROCESS_OUTPUT_BYTES // 2
    while chunk := stream.read(8192):
        total += len(chunk)
        if len(head) < half:
            head.extend(chunk[:half - len(head)])
        tail.extend(chunk)
        if len(tail) > half:
            del tail[:-half]
    if total <= half:
        data = bytes(tail)
    elif total <= _MAX_PROCESS_OUTPUT_BYTES:
        data = bytes(head + tail)
    else:
        data = bytes(head) + b"\n[mp_sdk_process_output_truncated]\n" + bytes(tail)
    result[name] = data


def _default_runner(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
    """subprocess.run equivalent with continuously drained, memory-bounded stdout/stderr."""
    kwargs.pop("check", None)
    raw_timeout = kwargs.pop("timeout", None)
    if raw_timeout is not None and not isinstance(raw_timeout, (int, float)):
        raise TypeError("timeout_must_be_real")
    timeout = raw_timeout
    with subprocess.Popen(*args, **kwargs) as process:  # type: ignore[arg-type]
        results: dict[str, bytes] = {}
        readers: list[threading.Thread] = []
        for name in ("stdout", "stderr"):
            stream = getattr(process, name)
            if stream is None:
                continue
            reader = threading.Thread(
                target=_read_process_stream, args=(stream, results, name), daemon=True,
            )
            reader.start()
            readers.append(reader)
        try:
            returncode = process.wait(timeout=timeout)  # type: ignore[arg-type]
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            for reader in readers:
                reader.join()
            raise subprocess.TimeoutExpired(
                process.args,
                float(timeout) if timeout is not None else -1.0,
                output=results.get("stdout"),
                stderr=results.get("stderr"),
            )
        for reader in readers:
            reader.join()
        return subprocess.CompletedProcess(
            process.args, returncode, stdout=results.get("stdout"), stderr=results.get("stderr"),
        )


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _decode(data: bytes | None) -> str:
    return (data or b"").decode("utf-8", errors="replace")


def _captured_output(completed: subprocess.CompletedProcess[bytes], stream: str) -> bytes:
    """Apply the same bounded head+tail policy to injected process runners."""
    return _bounded_output_bytes(getattr(completed, stream) or b"")


def _bounded_stderr(data: bytes | None) -> str:
    text = _decode(data)
    if len(text) <= _MAX_STDERR_CHARS:
        return text
    return text[:_MAX_STDERR_CHARS] + "\n[mp_sdk_stderr_truncated]"


def _diagnostic_lines(output: str) -> list[str]:
    """Return bounded official output for direct recovery instead of blind formula bisection."""
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return [line[:1000] for line in lines[:100]]


def _warning_lines(output: str) -> list[str]:
    """Keep actionable warnings, not successful ``Total warnings: 0`` summaries."""
    warnings: list[str] = []
    seen: set[str] = set()
    for line in _diagnostic_lines(output):
        if "warning" not in line.casefold() or _ZERO_WARNINGS.search(line):
            continue
        if line not in seen:
            warnings.append(line)
            seen.add(line)
    return warnings


def _unique(items: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(items))


def _statistics(stderr: bytes | None) -> dict[str, int]:
    text = _decode(stderr)
    values: dict[str, int] = {}
    for name, pattern in _STATS.items():
        matches = pattern.findall(text)
        if len(matches) != 1:
            raise ValueError("statistics")
        values[name] = int(matches[0])
    if values["total"] < 1 or values["normalized"] + values["not_normalized"] != values["total"]:
        raise ValueError("statistics_total")
    return values


def _same(left: object, right: object) -> bool:
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_same(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_same(a, b) for a, b in zip(left, right, strict=True))
    return type(left) is type(right) and left == right


def _pointer_token(value: str) -> str:
    return value.replace("~", "~0").replace("/", "~1")


def _event_diffs(expected: object, actual: object, path: str = "") -> list[MpEventDiff]:
    """Build a bounded structural diff without conflating JSON null with a missing field."""
    diffs: list[MpEventDiff] = []

    def visit(left: object, right: object, current: str) -> None:
        if len(diffs) >= _MAX_DIFFS or _same(left, right):
            return
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(set(left) | set(right)):
                if len(diffs) >= _MAX_DIFFS:
                    break
                child = f"{current}/{_pointer_token(str(key))}"
                if key not in right:
                    diffs.append(MpEventDiff(path=child, change="missing", expected=left[key]))
                elif key not in left:
                    diffs.append(MpEventDiff(path=child, change="unexpected", actual=right[key]))
                else:
                    visit(left[key], right[key], child)
            return
        if isinstance(left, list) and isinstance(right, list):
            for index in range(max(len(left), len(right))):
                if len(diffs) >= _MAX_DIFFS:
                    break
                child = f"{current}/{index}"
                if index >= len(right):
                    diffs.append(MpEventDiff(path=child, change="missing", expected=left[index]))
                elif index >= len(left):
                    diffs.append(MpEventDiff(path=child, change="unexpected", actual=right[index]))
                else:
                    visit(left[index], right[index], child)
            return
        change: Literal["type_mismatch", "value_mismatch"] = (
            "value_mismatch" if type(left) is type(right) else "type_mismatch"
        )
        diffs.append(MpEventDiff(path=current, change=change, expected=left, actual=right))

    visit(expected, actual, path)
    return diffs


class _Deadline:
    def __init__(self, seconds: float) -> None:
        self.started = time.monotonic()
        self.seconds = seconds

    def remaining(self) -> float:
        return self.seconds - (time.monotonic() - self.started)

    def process_timeout(self, per_process: float) -> float | None:
        remaining = self.remaining()
        if remaining <= 0:
            return None
        return min(per_process, remaining)


class MpSiemSdk:
    """Run official SDK processes with isolated files and bounded in-memory caches."""

    def __init__(
        self,
        *,
        runner: ProcessRunner | None = None,
        cache_entries: int = 16,
        cache_bytes: int = 64_000_000,
    ) -> None:
        if cache_entries < 0 or cache_bytes < 0:
            raise ValueError("mp_sdk_config_invalid:cache_bounds")
        self._runner = runner or _default_runner
        self._cache_entries = cache_entries
        self._cache_bytes = cache_bytes
        self._compile_cache: OrderedDict[CacheKey, MpCompileReport] = OrderedDict()
        self._replay_cache: OrderedDict[CacheKey, MpReplayReport] = OrderedDict()
        self._compile_cache_sizes: dict[CacheKey, int] = {}
        self._replay_cache_sizes: dict[CacheKey, int] = {}
        self._compile_cache_bytes = 0
        self._replay_cache_bytes = 0
        self._cache_lock = threading.RLock()

    def clear_cache(self) -> None:
        """Drop controller-local graph and expectation-independent replay snapshots."""
        with self._cache_lock:
            self._compile_cache.clear()
            self._replay_cache.clear()
            self._compile_cache_sizes.clear()
            self._replay_cache_sizes.clear()
            self._compile_cache_bytes = 0
            self._replay_cache_bytes = 0

    def validate(self, formula: str, evidence: Sequence[MpEvidenceCase], config: MpSiemSdkConfig) -> MpValidationReport:
        """Compile, replay and compare while preserving the original one-call report contract."""
        started = time.monotonic()
        deadline = _Deadline(config.overall_timeout_seconds)
        try:
            formula_hash = _sha256_bytes(formula.encode("utf-8"))
        except UnicodeEncodeError:
            return self._validation_failure(
                "mp_sdk_config_invalid:formula_encoding",
                formula_hash="",
                started=started,
            )
        try:
            self._check_config(config)
            self._check_formula(formula, config)
            self._check_evidence(evidence, config)
        except (OSError, ValueError) as error:
            return self._validation_failure(
                str(error) if isinstance(error, ValueError) else f"mp_sdk_filesystem_failed:config:{type(error).__name__}",
                formula_hash=formula_hash,
                started=started,
            )
        config_ms = (time.monotonic() - started) * 1000
        if deadline.remaining() <= 0:
            return self._validation_failure("mp_sdk_timeout:overall", formula_hash=formula_hash, started=started)

        compiled = self.compile_formula(formula, config, _deadline=deadline)
        if not compiled.ok or compiled.artifact is None:
            return MpValidationReport(
                ok=False,
                graph_ok=False,
                replay_ok=False,
                errors=compiled.errors,
                diagnostics=compiled.diagnostics,
                warnings=compiled.warnings,
                formula_sha256=formula_hash,
                graph_sha256=compiled.graph_sha256,
                config_fingerprint=compiled.config_fingerprint,
                environment_fingerprint=compiled.environment_fingerprint,
                timings_ms=self._stage_timings(started, config_ms, compiled, None, None),
                cache_hits=["compile"] if compiled.cache_hit else [],
                attempts={"compile": compiled.attempts} if compiled.attempts > 1 else {},
            )

        replayed = self.replay(compiled.artifact, evidence, config, _deadline=deadline)
        report = self.compare(replayed, evidence)
        report.diagnostics = _unique([*compiled.diagnostics, *report.diagnostics])
        report.warnings = _unique([*compiled.warnings, *report.warnings])
        report.timings_ms = self._stage_timings(started, config_ms, compiled, replayed, report)
        report.cache_hits = [
            stage
            for stage, hit in (("compile", compiled.cache_hit), ("replay", replayed.cache_hit))
            if hit
        ]
        if compiled.attempts > 1 or replayed.attempts > 1:
            report.attempts = {"compile": compiled.attempts, "replay": replayed.attempts}
        return report

    def compile_formula(
        self,
        formula: str,
        config: MpSiemSdkConfig,
        *,
        _deadline: _Deadline | None = None,
    ) -> MpCompileReport:
        """Compile with bounded retries for transient rcc process failures within one deadline."""
        from mp_siem_sdk.services.retry import is_retryable_report, retry_delay

        deadline = _deadline or _Deadline(config.overall_timeout_seconds)
        attempts = 0
        while True:
            attempts += 1
            report = self._compile_formula_once(formula, config, _deadline=deadline)
            report = report.model_copy(update={"attempts": attempts})
            if report.ok or attempts > config.process_retries or not is_retryable_report(report):
                return report
            remaining = deadline.remaining()
            if remaining <= 0:
                return report
            time.sleep(min(retry_delay(attempts, config.retry_backoff_seconds), remaining))

    def _compile_formula_once(
        self,
        formula: str,
        config: MpSiemSdkConfig,
        *,
        _deadline: _Deadline,
    ) -> MpCompileReport:
        """Compile formula.xp with rcc and return controller-owned immutable graph bytes."""
        started = time.monotonic()
        deadline = _deadline or _Deadline(config.overall_timeout_seconds)
        try:
            formula_bytes = formula.encode("utf-8")
        except UnicodeEncodeError:
            return MpCompileReport(
                ok=False,
                errors=["mp_sdk_config_invalid:formula_encoding"],
                timings_ms={"total": self._elapsed(started)},
            )
        formula_hash = _sha256_bytes(formula_bytes)
        try:
            self._check_config(config)
            self._check_formula(formula, config)
            config_fingerprint = self._config_fingerprint(config)
            environment_fingerprint = self._environment_fingerprint(config)
            automatic = self._automatic_fields(config.taxonomy, config.max_support_file_bytes)
        except (OSError, ValueError) as error:
            return MpCompileReport(
                ok=False,
                errors=[self._typed_config_error(error, "config")],
                formula_sha256=formula_hash,
                timings_ms={"total": self._elapsed(started)},
            )
        key = ("compile", formula_hash, config_fingerprint, environment_fingerprint)
        cached = self._get_compile(key)
        if cached is not None:
            cached.timings_ms = {"total": self._elapsed(started)}
            return cached

        diagnostics: list[str] = []
        warnings: list[str] = []
        graph_hash = ""
        try:
            with tempfile.TemporaryDirectory(prefix="mp-siem-sdk-compile-") as temporary:
                root = Path(temporary)
                formula_path = root / "formula.xp"
                graph_path = root / "formulas_graph.json"
                schema_path = root / "schema.json"
                appendix_path = root / "appendix.xp"
                formula_path.write_bytes(formula_bytes)
                schema_path.write_bytes(
                    self._read_support(config.schema_file, config.max_support_file_bytes)
                    if config.schema_file
                    else b"{}"
                )
                appendix_path.write_bytes(
                    self._read_support(config.appendix, config.max_support_file_bytes) if config.appendix else b""
                )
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
                timeout = deadline.process_timeout(config.timeout_seconds)
                if timeout is None:
                    return self._compile_failure(
                        "mp_sdk_timeout:overall", formula_hash, config_fingerprint, environment_fingerprint, started
                    )
                process_started = time.monotonic()
                try:
                    completed = self._runner(
                        command,
                        env=self._runtime_environment(config),
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        timeout=timeout,
                        check=False,
                        shell=False,
                        text=False,
                    )
                except subprocess.TimeoutExpired:
                    return self._compile_failure(
                        "mp_sdk_timeout:compile", formula_hash, config_fingerprint, environment_fingerprint, started
                    )
                except OSError as error:
                    return self._compile_failure(
                        f"mp_sdk_process_failed:{type(error).__name__}",
                        formula_hash,
                        config_fingerprint,
                        environment_fingerprint,
                        started,
                    )
                process_ms = self._elapsed(process_started)
                output = _decode(_captured_output(completed, "stdout")) + _decode(
                    _captured_output(completed, "stderr")
                )
                diagnostics = _diagnostic_lines(output)
                warnings = _warning_lines(output)
                if completed.returncode != 0 or not graph_path.is_file():
                    report = self._compile_failure(
                        f"mp_sdk_rcc_failed:{completed.returncode}",
                        formula_hash,
                        config_fingerprint,
                        environment_fingerprint,
                        started,
                        diagnostics=diagnostics,
                        warnings=warnings,
                    )
                    report.timings_ms["rcc"] = process_ms
                    return report
                graph_bytes = self._read_bounded(graph_path, config.max_graph_bytes)
                graph_hash = _sha256_bytes(graph_bytes)
        except OSError as error:
            return self._compile_failure(
                f"mp_sdk_filesystem_failed:compile:{type(error).__name__}",
                formula_hash,
                config_fingerprint,
                environment_fingerprint,
                started,
                diagnostics=diagnostics,
                warnings=warnings,
            )
        except ValueError as error:
            code = str(error)
            if not code.startswith("mp_sdk_"):
                code = f"mp_sdk_invalid_output:{code}"
            return self._compile_failure(
                code,
                formula_hash,
                config_fingerprint,
                environment_fingerprint,
                started,
                diagnostics=diagnostics,
                warnings=warnings,
            )

        artifact = MpGraphArtifact(
            graph_bytes=graph_bytes,
            graph_sha256=graph_hash,
            formula_sha256=formula_hash,
            config_fingerprint=config_fingerprint,
            environment_fingerprint=environment_fingerprint,
            automatic_fields=frozenset(automatic),
        )
        report = MpCompileReport(
            ok=True,
            artifact=artifact,
            warnings=warnings,
            formula_sha256=formula_hash,
            graph_sha256=graph_hash,
            config_fingerprint=config_fingerprint,
            environment_fingerprint=environment_fingerprint,
            timings_ms={"total": self._elapsed(started)},
        )
        self._put_compile(key, report)
        return report.model_copy(deep=True)

    def replay(
        self,
        artifact: MpGraphArtifact,
        evidence: Sequence[MpEvidenceCase],
        config: MpSiemSdkConfig,
        *,
        _deadline: _Deadline | None = None,
    ) -> MpReplayReport:
        """Replay with bounded retries for transient normalizer failures within one deadline."""
        from mp_siem_sdk.services.retry import is_retryable_report, retry_delay

        deadline = _deadline or _Deadline(config.overall_timeout_seconds)
        attempts = 0
        while True:
            attempts += 1
            report = self._replay_once(artifact, evidence, config, _deadline=deadline)
            report = report.model_copy(update={"attempts": attempts})
            if report.ok or attempts > config.process_retries or not is_retryable_report(report):
                return report
            remaining = deadline.remaining()
            if remaining <= 0:
                return report
            time.sleep(min(retry_delay(attempts, config.retry_backoff_seconds), remaining))

    def _replay_once(
        self,
        artifact: MpGraphArtifact,
        evidence: Sequence[MpEvidenceCase],
        config: MpSiemSdkConfig,
        *,
        _deadline: _Deadline,
    ) -> MpReplayReport:
        """Replay RAW cases using normalizer-cli --trace, without applying expectations."""
        started = time.monotonic()
        deadline = _deadline or _Deadline(config.overall_timeout_seconds)
        try:
            self._check_config(config)
            self._check_evidence(evidence, config)
            config_fingerprint = self._config_fingerprint(config)
            environment_fingerprint = self._environment_fingerprint(config)
            if len(artifact.graph_bytes) > config.max_graph_bytes:
                raise ValueError("mp_sdk_config_invalid:artifact_graph_too_large")
            if _sha256_bytes(artifact.graph_bytes) != artifact.graph_sha256:
                raise ValueError("mp_sdk_config_invalid:artifact_graph_hash")
            if config_fingerprint != artifact.config_fingerprint:
                raise ValueError("mp_sdk_config_invalid:artifact_config_mismatch")
            if environment_fingerprint != artifact.environment_fingerprint:
                raise ValueError("mp_sdk_config_invalid:artifact_environment_mismatch")
        except (OSError, ValueError) as error:
            return MpReplayReport(
                ok=False,
                graph_sha256=artifact.graph_sha256,
                formula_sha256=artifact.formula_sha256,
                config_fingerprint=artifact.config_fingerprint,
                environment_fingerprint=artifact.environment_fingerprint,
                errors=[self._typed_config_error(error, "replay")],
                timings_ms={"total": self._elapsed(started)},
            )
        raw_identity = _sha256_bytes(json.dumps([
            [case.case_id, _sha256_bytes(case.raw.encode("utf-8"))]
            for case in evidence
        ]).encode("utf-8"))
        key = (
            "replay",
            artifact.graph_sha256,
            config_fingerprint,
            environment_fingerprint,
            tuple(sorted(artifact.automatic_fields)),
            raw_identity,
        )
        cached = self._get_replay(key)
        if cached is not None:
            cached.timings_ms = {"total": self._elapsed(started)}
            return cached

        cases: list[MpObservedCase] = []
        try:
            with tempfile.TemporaryDirectory(prefix="mp-siem-sdk-replay-") as temporary:
                root = Path(temporary)
                graph_path = root / "formulas_graph.json"
                graph_path.write_bytes(artifact.graph_bytes)
                case_root = root / "cases"
                case_root.mkdir()
                cases.extend(self._observe_cases(
                    evidence,
                    config,
                    graph_path,
                    case_root,
                    artifact.automatic_fields,
                    deadline,
                ))
        except OSError as error:
            return MpReplayReport(
                ok=False,
                graph_sha256=artifact.graph_sha256,
                formula_sha256=artifact.formula_sha256,
                config_fingerprint=artifact.config_fingerprint,
                environment_fingerprint=artifact.environment_fingerprint,
                cases=cases,
                errors=[f"mp_sdk_filesystem_failed:replay:{type(error).__name__}"],
                timings_ms={"total": self._elapsed(started)},
            )
        errors = [case.error or "mp_sdk_case_failed" for case in cases if case.status == "error"]
        report = MpReplayReport(
            ok=not errors,
            graph_sha256=artifact.graph_sha256,
            formula_sha256=artifact.formula_sha256,
            config_fingerprint=artifact.config_fingerprint,
            environment_fingerprint=artifact.environment_fingerprint,
            cases=cases,
            errors=errors,
            warnings=_unique([warning for case in cases for warning in case.warnings]),
            timings_ms={"total": self._elapsed(started)},
        )
        if report.ok:
            self._put_replay(key, report)
        return report.model_copy(deep=True)

    def compare(self, replayed: MpReplayReport, evidence: Sequence[MpEvidenceCase]) -> MpValidationReport:
        """Apply current expectations to cached observations without running either SDK process."""
        started = time.monotonic()
        observed_by_id = {case.case_id: case for case in replayed.cases}
        cases: list[MpCaseResult] = []
        errors: list[str] = []
        try:
            self._check_evidence_identity(evidence)
        except ValueError as error:
            errors.append(str(error))
        if len(observed_by_id) != len(replayed.cases):
            errors.append("mp_sdk_config_invalid:duplicate_replay_case_id")
        if len(observed_by_id) != len(evidence) or set(observed_by_id) != {case.case_id for case in evidence}:
            errors.append("mp_sdk_config_invalid:replay_case_mismatch")

        for expected in evidence:
            observed = observed_by_id.get(expected.case_id)
            if observed is None:
                errors.append("mp_sdk_config_invalid:missing_replay_case")
                cases.append(
                    MpCaseResult(
                        case_id=expected.case_id,
                        ok=False,
                        status="error",
                        expected_event=expected.expected_event,
                        error="mp_sdk_config_invalid:missing_replay_case",
                    )
                )
                continue
            result = self._compare_case(observed, expected)
            cases.append(result)
            if not result.ok:
                errors.append(result.error or "mp_sdk_case_failed")
        if not replayed.cases and replayed.errors:
            errors = list(replayed.errors)
        replay_ok = not errors and all(case.ok for case in cases) and replayed.ok
        return MpValidationReport(
            ok=replay_ok,
            graph_ok=True,
            replay_ok=replay_ok,
            errors=_unique(errors),
            diagnostics=list(replayed.diagnostics),
            warnings=list(replayed.warnings),
            formula_sha256=replayed.formula_sha256,
            graph_sha256=replayed.graph_sha256,
            cases=cases,
            config_fingerprint=replayed.config_fingerprint,
            environment_fingerprint=replayed.environment_fingerprint,
            timings_ms={"compare": self._elapsed(started)},
        )

    @staticmethod
    def _compare_case(observed: MpObservedCase, expected: MpEvidenceCase) -> MpCaseResult:
        values = {
            "case_id": expected.case_id,
            "raw_sha256": observed.raw_sha256,
            "status": observed.status,
            "expected_event": expected.expected_event,
            "actual_event": observed.actual_event,
            "exit_code": observed.exit_code,
            "stderr": observed.stderr,
            "trace_exit_code": observed.trace_exit_code,
            "trace": observed.trace,
            "diagnostics": observed.diagnostics,
            "warnings": observed.warnings,
            "duration_ms": observed.duration_ms,
        }
        if observed.status == "error":
            return MpCaseResult(**values, ok=False, error=observed.error or "mp_sdk_case_failed")
        if observed.raw_sha256 != _sha256_bytes(expected.raw.encode("utf-8")):
            return MpCaseResult(**values, ok=False, error="mp_sdk_config_invalid:replay_raw_mismatch")
        if expected.expect == "rejected":
            if observed.status == "normalized":
                return MpCaseResult(**values, ok=False, error="mp_sdk_expected_rejection")
            return MpCaseResult(**values, ok=True)
        if observed.status == "rejected":
            return MpCaseResult(**values, ok=False, error="mp_sdk_expected_normalized")
        if expected.expected_event is not None and not _same(observed.actual_event, expected.expected_event):
            return MpCaseResult(
                **values,
                ok=False,
                error="mp_sdk_event_mismatch",
                field_diffs=_event_diffs(expected.expected_event, observed.actual_event),
            )
        return MpCaseResult(**values, ok=True)

    def _observe_cases(
        self,
        evidence: Sequence[MpEvidenceCase],
        config: MpSiemSdkConfig,
        graph: Path,
        case_root: Path,
        automatic: frozenset[str],
        deadline: _Deadline,
    ) -> list[MpObservedCase]:
        """Use the official streaming mode, falling back to isolated cases on any inconsistency."""
        if len(evidence) == 1:
            return [self._observe_case(evidence[0], config, graph, case_root / "000000", automatic, deadline)]
        try:
            return self._observe_batch(evidence, config, graph, case_root / "batch", automatic, deadline)
        except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError, subprocess.TimeoutExpired):
            return [
                self._observe_case(case, config, graph, case_root / f"{index:06d}", automatic, deadline)
                for index, case in enumerate(evidence)
            ]

    @staticmethod
    def _read_jsonl(path: Path, limit: int) -> list[dict]:
        """Read bounded official JSONL without accepting truncated or non-object events."""
        if not path.is_file():
            return []
        events = []
        with path.open("rb") as stream:
            while line := stream.readline(limit + 1):
                if len(line) > limit:
                    raise ValueError(f"mp_sdk_invalid_output:file_too_large:{path.name}")
                if not line.strip():
                    continue
                event = json.loads(
                    line.decode("utf-8"),
                    object_pairs_hook=_strict_pairs,
                    parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"json_constant:{value}")),
                )
                if not isinstance(event, dict):
                    raise ValueError("mp_sdk_invalid_output:event_shape")
                events.append(event)
        return events

    def _observe_batch(
        self,
        evidence: Sequence[MpEvidenceCase],
        config: MpSiemSdkConfig,
        graph: Path,
        batch_dir: Path,
        automatic: frozenset[str],
        deadline: _Deadline,
    ) -> list[MpObservedCase]:
        """Replay a complete batch through one official process and map exact RAW bodies back to cases."""
        started = time.monotonic()
        batch_dir.mkdir()
        raw_path = batch_dir / "raw.txt"
        normalized_path = batch_dir / "normalized.json"
        not_normalized_path = batch_dir / "not-normalized.json"
        raw_path.write_bytes(b"".join(case.raw.encode("utf-8") + b"\n" for case in evidence))
        command = [
            os.fspath(config.normalizer_cli),
            "--raw",
            "--mime=text/plain",
            "--stat",
            f"--not-norm={not_normalized_path}",
            os.fspath(graph),
        ]
        timeout = deadline.process_timeout(config.timeout_seconds)
        if timeout is None:
            raise ValueError("mp_sdk_timeout:overall")
        with raw_path.open("rb") as stdin, normalized_path.open("xb") as stdout:
            completed = self._runner(
                command,
                stdin=stdin,
                stdout=stdout,
                stderr=subprocess.PIPE,
                timeout=timeout,
                check=False,
                shell=False,
                text=False,
            )
        if completed.returncode != 0:
            raise ValueError("mp_sdk_process_failed:returncode")
        stderr_bytes = _captured_output(completed, "stderr")
        statistics = _statistics(stderr_bytes)
        normalized_events = self._read_jsonl(normalized_path, config.max_output_bytes)
        rejected_events = self._read_jsonl(not_normalized_path, config.max_output_bytes)
        if (
            statistics["normalized"] != len(normalized_events)
            or statistics["not_normalized"] != len(rejected_events)
            or statistics["total"] != len(evidence)
        ):
            raise ValueError("mp_sdk_invalid_output:event_count")

        expected_raws = {case.raw for case in evidence}
        outcomes: dict[str, list[tuple[str, dict]]] = {case.raw: [] for case in evidence}
        for status, events in (("normalized", normalized_events), ("rejected", rejected_events)):
            for event in events:
                raw = event.get("body")
                if not isinstance(raw, str) or raw not in expected_raws:
                    raise ValueError("mp_sdk_invalid_output:event_body")
                outcomes[raw].append((status, event))
        assigned = []
        for case in evidence:
            if not outcomes[case.raw]:
                raise ValueError("mp_sdk_invalid_output:event_count")
            assigned.append(outcomes[case.raw].pop(0))
        if any(outcomes.values()):
            raise ValueError("mp_sdk_invalid_output:event_count")

        traced = [
            index
            for index, (status, _event) in enumerate(assigned)
            if not config.trace_rejected_only or status != "normalized"
        ]
        trace_exit_code, traces = self._trace_batch(
            evidence,
            config,
            graph,
            raw_path,
            batch_dir,
            deadline,
            traced,
        ) if traced else (None, {})

        results = []
        stderr = _bounded_stderr(stderr_bytes)
        for index, (case, (status, event)) in enumerate(zip(evidence, assigned, strict=True)):
            trace = traces.get(index, "")
            common = {
                "case_id": case.case_id,
                "raw_sha256": _sha256_bytes(case.raw.encode("utf-8")),
                "exit_code": completed.returncode,
                "stderr": stderr,
                "trace_exit_code": trace_exit_code if index in traced else None,
                "trace": trace,
                "diagnostics": _diagnostic_lines(stderr + "\n" + trace),
                "warnings": _warning_lines(stderr + "\n" + trace),
                "duration_ms": self._elapsed(started),
            }
            if status == "rejected":
                results.append(MpObservedCase(**common, status="rejected"))
                continue
            actual = {key: value for key, value in event.items() if key not in automatic}
            results.append(MpObservedCase(**common, status="normalized", actual_event=actual))
        return results

    def _trace_batch(
        self,
        evidence: Sequence[MpEvidenceCase],
        config: MpSiemSdkConfig,
        graph: Path,
        raw_path: Path,
        batch_dir: Path,
        deadline: _Deadline,
        traced: list[int],
    ) -> tuple[int, dict[int, str]]:
        """Read official per-input trace sections from one streaming trace process."""
        command = [
            os.fspath(config.normalizer_cli),
            "--raw",
            "--mime=text/plain",
            "--trace",
            f"--not-norm={batch_dir / 'trace-not-normalized.json'}",
            os.fspath(graph),
        ]
        timeout = deadline.process_timeout(config.timeout_seconds)
        if timeout is None:
            raise ValueError("mp_sdk_timeout:overall")
        with raw_path.open("rb") as stdin:
            completed = self._runner(
                command,
                stdin=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
                check=False,
                shell=False,
                text=False,
            )
        if completed.returncode != 0:
            raise ValueError("mp_sdk_process_failed:trace_returncode")
        text = _decode(_captured_output(completed, "stdout"))
        matches = list(_TRACE_SECTION.finditer(text))
        wanted = set(traced)
        traces = {}
        for position, match in enumerate(matches):
            index = int(match.group(1)) - 1
            if index not in wanted or index in traces:
                continue
            end = matches[position + 1].start() if position + 1 < len(matches) else len(text)
            section = text[match.start():end]
            traces[index] = (
                "[normalizer --trace stdout]\n"
                + _bounded_stderr(section.encode("utf-8"))
                + "\n[normalizer --trace stderr]\n"
                + _bounded_stderr(_captured_output(completed, "stderr"))
            )
        if set(traces) != wanted or not 0 <= min(wanted, default=0) < len(evidence):
            raise ValueError("mp_sdk_invalid_output:trace_case_map")
        return completed.returncode, traces

    def _observe_case(
        self,
        case: MpEvidenceCase,
        config: MpSiemSdkConfig,
        graph: Path,
        case_dir: Path,
        automatic: frozenset[str],
        deadline: _Deadline,
    ) -> MpObservedCase:
        started = time.monotonic()
        exit_code: int | None = None
        trace_exit_code: int | None = None
        stderr_bytes = b""
        stderr = ""
        trace = ""
        try:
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
            timeout = deadline.process_timeout(config.timeout_seconds)
            if timeout is None:
                return MpObservedCase(case_id=case.case_id, status="error", error="mp_sdk_timeout:overall")
            with raw_path.open("rb") as stdin, normalized_path.open("xb") as stdout:
                try:
                    completed = self._runner(
                        command,
                        stdin=stdin,
                        stdout=stdout,
                        stderr=subprocess.PIPE,
                        timeout=timeout,
                        check=False,
                        shell=False,
                        text=False,
                    )
                except subprocess.TimeoutExpired:
                    return MpObservedCase(
                        case_id=case.case_id,
                        status="error",
                        error=f"mp_sdk_timeout:replay:{case.case_id}",
                        duration_ms=self._elapsed(started),
                    )
                except OSError as error:
                    return MpObservedCase(
                        case_id=case.case_id,
                        status="error",
                        error=f"mp_sdk_process_failed:{type(error).__name__}",
                        duration_ms=self._elapsed(started),
                    )
            stderr_bytes = _captured_output(completed, "stderr")
            exit_code = completed.returncode
            stderr = _bounded_stderr(stderr_bytes)
            if config.trace_rejected_only and completed.returncode == 0 and _statistics(stderr_bytes)["normalized"] == 1:
                trace_exit_code, trace, trace_error = None, "", None
            else:
                trace_exit_code, trace, trace_error = self._trace_case(case, config, graph, raw_path, case_dir, deadline)
            diagnostics = _diagnostic_lines(stderr + "\n" + trace)
            warnings = _warning_lines(stderr + "\n" + trace)
            common = {
                "case_id": case.case_id,
                "raw_sha256": _sha256_bytes(case.raw.encode("utf-8")),
                "exit_code": exit_code,
                "stderr": stderr,
                "trace_exit_code": trace_exit_code,
                "trace": trace,
                "diagnostics": diagnostics,
                "warnings": warnings,
                "duration_ms": self._elapsed(started),
            }
            if completed.returncode != 0:
                return MpObservedCase(**common, status="error", error="mp_sdk_process_failed:returncode")
            if trace_error is not None:
                return MpObservedCase(**common, status="error", error=trace_error)
            statistics = _statistics(stderr_bytes)
            if statistics["normalized"] == 1:
                actual = json.loads(
                    self._read_bounded(normalized_path, config.max_output_bytes).decode("utf-8"),
                    object_pairs_hook=_strict_pairs,
                    parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"json_constant:{value}")),
                )
                if not isinstance(actual, dict):
                    return MpObservedCase(**common, status="error", error="mp_sdk_invalid_output:event_shape")
                actual_nonautomatic = {key: value for key, value in actual.items() if key not in automatic}
                return MpObservedCase(**common, status="normalized", actual_event=actual_nonautomatic)
            if (
                self._read_bounded(normalized_path, config.max_output_bytes).strip()
                or not not_normalized_path.is_file()
                or not self._read_bounded(not_normalized_path, config.max_output_bytes).strip()
            ):
                return MpObservedCase(**common, status="error", error="mp_sdk_invalid_output:rejection_artifact")
            return MpObservedCase(**common, status="rejected")
        except OSError as error:
            return MpObservedCase(
                case_id=case.case_id,
                status="error",
                error=f"mp_sdk_filesystem_failed:replay:{type(error).__name__}",
                exit_code=exit_code,
                stderr=stderr,
                trace_exit_code=trace_exit_code,
                trace=trace,
                diagnostics=_diagnostic_lines(stderr + "\n" + trace),
                warnings=_warning_lines(stderr + "\n" + trace),
                duration_ms=self._elapsed(started),
            )
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError) as error:
            code = str(error)
            if code.startswith("mp_sdk_"):
                message = code
            else:
                message = f"mp_sdk_invalid_output:{code}"
            return MpObservedCase(
                case_id=case.case_id,
                status="error",
                error=message,
                exit_code=exit_code,
                stderr=stderr,
                trace_exit_code=trace_exit_code,
                trace=trace,
                diagnostics=_diagnostic_lines(stderr + "\n" + trace),
                warnings=_warning_lines(stderr + "\n" + trace),
                duration_ms=self._elapsed(started),
            )

    def _trace_case(
        self,
        case: MpEvidenceCase,
        config: MpSiemSdkConfig,
        graph: Path,
        raw_path: Path,
        case_dir: Path,
        deadline: _Deadline,
    ) -> tuple[int | None, str, str | None]:
        """Capture human trace separately: --trace replaces normalized stdout with trace text."""
        trace_not_normalized = case_dir / "trace-not-normalized.json"
        command = [
            os.fspath(config.normalizer_cli),
            "--raw",
            "--mime=text/plain",
            "--trace",
            f"--not-norm={trace_not_normalized}",
            os.fspath(graph),
        ]
        timeout = deadline.process_timeout(config.timeout_seconds)
        if timeout is None:
            return None, "", "mp_sdk_timeout:overall"
        try:
            with raw_path.open("rb") as stdin:
                completed = self._runner(
                    command,
                    stdin=stdin,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=timeout,
                    check=False,
                    shell=False,
                    text=False,
                )
        except subprocess.TimeoutExpired:
            return None, "", f"mp_sdk_timeout:trace:{case.case_id}"
        except OSError as error:
            return None, "", f"mp_sdk_process_failed:trace:{type(error).__name__}"
        trace = (
            "[normalizer --trace stdout]\n"
            + _bounded_stderr(_captured_output(completed, "stdout"))
            + "\n[normalizer --trace stderr]\n"
            + _bounded_stderr(_captured_output(completed, "stderr"))
        )
        error = "mp_sdk_process_failed:trace_returncode" if completed.returncode != 0 else None
        return completed.returncode, trace, error

    @staticmethod
    def _check_config(config: MpSiemSdkConfig) -> None:
        required_files = {
            "normalizer_cli": config.normalizer_cli,
            "rcc": config.rcc,
            "taxonomy": config.taxonomy,
        }
        for name, path in required_files.items():
            if not path.is_file():
                raise ValueError(f"mp_sdk_config_invalid:{name}:{path}")
        if not config.knowledge_base.exists():
            raise ValueError(f"mp_sdk_config_invalid:knowledge_base:{config.knowledge_base}")
        for name, path in (("schema_file", config.schema_file), ("appendix", config.appendix)):
            if path is not None and not path.is_file():
                raise ValueError(f"mp_sdk_config_invalid:{name}:{path}")
        for name, path in (("lib_path", config.lib_path), ("dotnet_root", config.dotnet_root)):
            if path is not None and not path.is_dir():
                raise ValueError(f"mp_sdk_config_invalid:{name}:{path}")

    @staticmethod
    def _check_formula(formula: str, config: MpSiemSdkConfig) -> None:
        if len(formula.encode("utf-8")) > config.max_formula_bytes:
            raise ValueError("mp_sdk_config_invalid:formula_too_large")

    @classmethod
    def _check_evidence(cls, evidence: Sequence[MpEvidenceCase], config: MpSiemSdkConfig) -> None:
        cls._check_evidence_identity(evidence)
        if len(evidence) > config.max_cases:
            raise ValueError(f"mp_sdk_config_invalid:too_many_cases:{config.max_cases}")
        for case in evidence:
            if "\n" in case.raw or "\r" in case.raw:
                raise ValueError(f"mp_sdk_config_invalid:multiline_raw:{case.case_id}")
            try:
                raw_size = len(case.raw.encode("utf-8"))
            except UnicodeEncodeError as error:
                raise ValueError(f"mp_sdk_config_invalid:raw_encoding:{case.case_id}") from error
            if raw_size > config.max_raw_bytes:
                raise ValueError(f"mp_sdk_config_invalid:raw_too_large:{case.case_id}")

    @staticmethod
    def _check_evidence_identity(evidence: Sequence[MpEvidenceCase]) -> None:
        if not evidence:
            raise ValueError("mp_sdk_config_invalid:evidence_empty")
        seen: set[str] = set()
        for case in evidence:
            if case.case_id in seen:
                raise ValueError(f"mp_sdk_config_invalid:duplicate_case_id:{case.case_id}")
            seen.add(case.case_id)

    @staticmethod
    def _read_bounded(path: Path, limit: int) -> bytes:
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError(f"mp_sdk_invalid_output:file_too_large:{path.name}")
        return data

    @staticmethod
    def _read_support(path: Path, limit: int) -> bytes:
        try:
            return MpSiemSdk._read_bounded(path, limit)
        except ValueError as error:
            raise ValueError(f"mp_sdk_config_invalid:support_file_too_large:{path.name}") from error

    @staticmethod
    def _automatic_fields(taxonomy: Path, limit: int) -> set[str]:
        try:
            data = json.loads(
                MpSiemSdk._read_support(taxonomy, limit).decode("utf-8"),
                object_pairs_hook=_strict_pairs,
            )
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError(f"mp_sdk_config_invalid:taxonomy_json:{error}") from error
        except ValueError as error:
            if str(error).startswith("mp_sdk_config_invalid:"):
                raise
            raise ValueError(f"mp_sdk_config_invalid:taxonomy_json:{error}") from error
        if not isinstance(data, dict):
            raise ValueError("mp_sdk_config_invalid:taxonomy_shape")
        return {
            name
            for name, definition in data.items()
            if isinstance(name, str) and isinstance(definition, dict) and definition.get("auto") is True
        }

    @classmethod
    def _fingerprint_content(cls, path: Path, config: MpSiemSdkConfig) -> list[str]:
        """Content-hash KB/lib files with explicit count and per-file size budgets."""
        if not path.is_dir():
            return [_sha256_bytes(cls._read_support(path, config.max_support_file_bytes))]
        files = sorted((item for item in path.rglob("*") if item.is_file()), key=os.fspath)
        if len(files) > _MAX_FINGERPRINT_FILES:
            raise ValueError(f"mp_sdk_config_invalid:fingerprint_file_budget:{path}")
        identity = []
        for child in files:
            identity.extend([
                os.fspath(child.relative_to(path)),
                _sha256_bytes(cls._read_support(child, config.max_support_file_bytes)),
            ])
        return identity

    @classmethod
    def identity_fingerprints(cls, config: MpSiemSdkConfig) -> dict[str, str]:
        """Recompute config/environment identities for an independent artifact handoff."""
        return {
            "config": cls._config_fingerprint(config),
            "environment": cls._environment_fingerprint(config),
        }

    @classmethod
    def _config_fingerprint(cls, config: MpSiemSdkConfig) -> str:
        digest = hashlib.sha256()
        digest.update(json.dumps(config.model_dump(mode="json"), sort_keys=True).encode("utf-8"))
        for path in (config.taxonomy, config.schema_file, config.appendix):
            if path is not None:
                digest.update(os.fspath(path).encode("utf-8", errors="surrogatepass"))
                digest.update(cls._read_support(path, config.max_support_file_bytes))
        for path in (config.rcc, config.normalizer_cli, config.knowledge_base, config.lib_path, config.dotnet_root):
            if path is None:
                continue
            stat = path.stat()
            identity = [os.fspath(path), str(stat.st_size), str(stat.st_mtime_ns)]
            if path in (config.rcc, config.normalizer_cli):
                with path.open("rb") as stream:
                    identity.append(hashlib.file_digest(stream, "sha256").hexdigest())
            if path in (config.knowledge_base, config.lib_path):
                identity.extend(cls._fingerprint_content(path, config))
            digest.update("\0".join(identity).encode("utf-8", errors="surrogatepass"))
        return digest.hexdigest()

    @staticmethod
    def _runtime_environment(config: MpSiemSdkConfig) -> dict[str, str]:
        env = os.environ.copy()
        if config.dotnet_root:
            env["DOTNET_ROOT"] = os.fspath(config.dotnet_root)
        return env

    @classmethod
    def _environment_fingerprint(cls, config: MpSiemSdkConfig) -> str:
        env = cls._runtime_environment(config)
        relevant = {
            name: env.get(name, "")
            for name in ("DOTNET_ROOT", "PATH", "LANG", "LC_ALL", "TZ")
        }
        return _sha256_bytes(json.dumps(relevant, sort_keys=True).encode("utf-8"))

    @staticmethod
    def _typed_config_error(error: OSError | ValueError, stage: str) -> str:
        if isinstance(error, OSError):
            return f"mp_sdk_filesystem_failed:{stage}:{type(error).__name__}"
        return str(error)

    @staticmethod
    def _elapsed(started: float) -> float:
        return round(max(0.0, (time.monotonic() - started) * 1000), 3)

    @staticmethod
    def _validation_failure(error: str, *, formula_hash: str, started: float) -> MpValidationReport:
        return MpValidationReport(
            ok=False,
            graph_ok=False,
            replay_ok=False,
            errors=[error],
            formula_sha256=formula_hash,
            timings_ms={"total": MpSiemSdk._elapsed(started)},
        )

    @staticmethod
    def _compile_failure(
        error: str,
        formula_hash: str,
        config_fingerprint: str,
        environment_fingerprint: str,
        started: float,
        *,
        diagnostics: list[str] | None = None,
        warnings: list[str] | None = None,
    ) -> MpCompileReport:
        return MpCompileReport(
            ok=False,
            errors=[error],
            diagnostics=diagnostics or [],
            warnings=warnings or [],
            formula_sha256=formula_hash,
            config_fingerprint=config_fingerprint,
            environment_fingerprint=environment_fingerprint,
            timings_ms={"total": MpSiemSdk._elapsed(started)},
        )

    def _stage_timings(
        self,
        started: float,
        config_ms: float,
        compiled: MpCompileReport,
        replayed: MpReplayReport | None,
        compared: MpValidationReport | None,
    ) -> dict[str, float]:
        timings = {
            "config": round(config_ms, 3),
            "compile": compiled.timings_ms.get("total", 0.0),
            "replay": replayed.timings_ms.get("total", 0.0) if replayed else 0.0,
            "compare": compared.timings_ms.get("compare", 0.0) if compared else 0.0,
            "total": self._elapsed(started),
        }
        if "rcc" in compiled.timings_ms:
            timings["rcc"] = compiled.timings_ms["rcc"]
        return timings

    def _get_compile(self, key: CacheKey) -> MpCompileReport | None:
        with self._cache_lock:
            report = self._compile_cache.get(key)
            if report is None:
                return None
            self._compile_cache.move_to_end(key)
            cached = report.model_copy(deep=True)
        cached.cache_hit = True
        return cached

    def _put_compile(self, key: CacheKey, report: MpCompileReport) -> None:
        size = len(report.model_dump_json()) + (len(report.artifact.graph_bytes) if report.artifact else 0)
        if self._cache_entries == 0 or self._cache_bytes == 0 or size > self._cache_bytes or not report.ok:
            return
        with self._cache_lock:
            previous = self._compile_cache_sizes.pop(key, 0)
            self._compile_cache_bytes -= previous
            self._compile_cache[key] = report.model_copy(deep=True)
            self._compile_cache_sizes[key] = size
            self._compile_cache_bytes += size
            self._compile_cache.move_to_end(key)
            while len(self._compile_cache) > self._cache_entries or self._compile_cache_bytes > self._cache_bytes:
                old_key, _ = self._compile_cache.popitem(last=False)
                self._compile_cache_bytes -= self._compile_cache_sizes.pop(old_key)

    def _get_replay(self, key: CacheKey) -> MpReplayReport | None:
        with self._cache_lock:
            report = self._replay_cache.get(key)
            if report is None:
                return None
            self._replay_cache.move_to_end(key)
            cached = report.model_copy(deep=True)
        cached.cache_hit = True
        return cached

    def _put_replay(self, key: CacheKey, report: MpReplayReport) -> None:
        size = len(report.model_dump_json())
        if self._cache_entries == 0 or self._cache_bytes == 0 or size > self._cache_bytes or not report.ok:
            return
        with self._cache_lock:
            previous = self._replay_cache_sizes.pop(key, 0)
            self._replay_cache_bytes -= previous
            self._replay_cache[key] = report.model_copy(deep=True)
            self._replay_cache_sizes[key] = size
            self._replay_cache_bytes += size
            self._replay_cache.move_to_end(key)
            while len(self._replay_cache) > self._cache_entries or self._replay_cache_bytes > self._cache_bytes:
                old_key, _ = self._replay_cache.popitem(last=False)
                self._replay_cache_bytes -= self._replay_cache_sizes.pop(old_key)


def _strict_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate_json_key:{key}")
        result[key] = value
    return result
