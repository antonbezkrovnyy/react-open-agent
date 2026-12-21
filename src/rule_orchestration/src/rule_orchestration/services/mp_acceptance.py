"""Fail-closed MP normalizer differential execution without claiming MP import acceptance.

The official normalizer-cli page documents its command line and per-run statistics, but not a
multi-event output framing/order contract. This adapter therefore runs one RAW evidence case per
process. A positive result must be one JSON object; a negative result is established only by the
statistics and a non-empty not-normalized artifact. No schema is invented for --not-norm.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Literal

from normalization_agent.engine.normalize import same_value
from rule_orchestration.domain.models.bundle import MpSiemVariant, RuleBundle
from rule_orchestration.domain.models.evidence import EvidenceCase, PositiveEvidenceCase
from rule_orchestration.engine.mp_siem import COORDINATED_MP_TAXONOMY
from rule_orchestration.engine.native import NativeLoweringError
from rule_orchestration.services.controller import RuleController
from rule_orchestration.services.mp_siem import render_mp_formula
from rule_orchestration.services.native import NativeBackend
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot


AcceptanceStatus = Literal["acceptance_unavailable", "failed"]
DifferentialStatus = Literal["not_run", "passed", "failed", "mp_acceptance_unsupported_output", "mp_acceptance_invalid_output"]
CaseStatus = Literal["acceptance_unavailable", "passed", "failed", "mp_acceptance_unsupported_output", "mp_acceptance_invalid_output"]
ProcessRunner = Callable[..., subprocess.CompletedProcess[bytes]]

_REQUIRED_SDK_LIBRARIES = ("icudt55.dll", "icuuc55.dll")
_STATS_PATTERNS = {
    "normalized": re.compile(r"^Normalized: ([0-9]+) \([0-9]+(?:\.[0-9]+)?%\)\r?$", re.MULTILINE),
    "not_normalized": re.compile(r"^Not normalized: ([0-9]+) \([0-9]+(?:\.[0-9]+)?%\)\r?$", re.MULTILINE),
    "total": re.compile(r"^Total: ([0-9]+)\r?$", re.MULTILINE),
}


@dataclass(frozen=True)
class MpAcceptanceEnvironment:
    """Caller-supplied MP SDK/KB inputs; the graph is prebuilt and is never compiled here."""

    normalizer_cli: str | Path | None = None
    formulas_graph: str | Path | None = None
    formulas_graph_bytes: bytes | None = None
    knowledge_base: str | Path | None = None
    sdk_library_dir: str | Path | None = None
    taxonomy: TaxonomySnapshot | None = None
    timeout_seconds: float = 30.0


@dataclass(frozen=True)
class MpAcceptanceCase:
    """One external process observation; passed describes only this normalizer differential case."""

    case_id: str
    kind: Literal["positive", "negative"]
    status: CaseStatus
    detail: str
    expected_event: dict[str, object] | None = None
    actual_event: dict[str, object] | None = None


@dataclass(frozen=True)
class MpAcceptanceReport:
    """Separate normalizer differential evidence from still-unavailable full MP acceptance."""

    state: AcceptanceStatus
    differential: DifferentialStatus
    mp_import: Literal["not_run"]
    detail: str
    spec_hash: str
    evidence_hash: str
    taxonomy_reference_hash: str
    formulas_graph_sha256: str
    normalizer_cli: str
    knowledge_base: str
    vendor_confirmed_evidence: bool
    processes_started: int
    cases: list[MpAcceptanceCase]


@dataclass(frozen=True)
class MpAcceptanceRun:
    """An external report and a bundle whose replay state is deliberately untouched."""

    report: MpAcceptanceReport
    bundle: RuleBundle


@dataclass(frozen=True)
class _Statistics:
    normalized: int
    not_normalized: int
    total: int


class _OutputContractError(ValueError):
    def __init__(self, status: Literal["mp_acceptance_unsupported_output", "mp_acceptance_invalid_output"], detail: str) -> None:
        super().__init__(detail)
        self.status: Literal["mp_acceptance_unsupported_output", "mp_acceptance_invalid_output"] = status
        self.detail = detail


def _default_runner(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(*args, **kwargs)  # type: ignore[arg-type,return-value]


def _resolve_executable(value: str | Path) -> Path | None:
    candidate = Path(value)
    try:
        if candidate.is_file():
            return candidate.resolve()
        located = shutil.which(os.fspath(value))
        if located is None:
            return None
        executable = Path(located)
        return executable.resolve() if executable.is_file() else None
    except OSError:
        return None


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _strict_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _reject_json_constant(value: str) -> object:
    raise ValueError


def _parse_single_event(path: Path) -> dict[str, object]:
    try:
        source = path.read_bytes().decode("utf-8")
        value = json.loads(
            source,
            object_pairs_hook=_strict_object,
            parse_constant=_reject_json_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise _OutputContractError(
            "mp_acceptance_invalid_output",
            f"Normalized stdout is not one strictly valid UTF-8 JSON value: {type(error).__name__}.",
        ) from error
    if not isinstance(value, dict):
        raise _OutputContractError(
            "mp_acceptance_unsupported_output",
            "Normalized stdout has valid JSON but is not one event object; arrays and streams are not inferred.",
        )
    return value


def _parse_statistics(stderr: bytes | str | None) -> _Statistics:
    if isinstance(stderr, bytes):
        try:
            text = stderr.decode("utf-8")
        except UnicodeDecodeError as error:
            raise _OutputContractError("mp_acceptance_invalid_output", "normalizer-cli stderr is not UTF-8.") from error
    elif isinstance(stderr, str):
        text = stderr
    else:
        raise _OutputContractError("mp_acceptance_invalid_output", "normalizer-cli statistics were not captured.")

    counts: dict[str, int] = {}
    for name, pattern in _STATS_PATTERNS.items():
        matches = pattern.findall(text)
        if len(matches) != 1:
            raise _OutputContractError(
                "mp_acceptance_invalid_output",
                f"Expected exactly one documented {name} statistics line for the single RAW event.",
            )
        counts[name] = int(matches[0])
    statistics = _Statistics(
        normalized=counts["normalized"],
        not_normalized=counts["not_normalized"],
        total=counts["total"],
    )
    if statistics.total != 1 or statistics.normalized + statistics.not_normalized != statistics.total:
        raise _OutputContractError(
            "mp_acceptance_invalid_output",
            "normalizer-cli statistics are inconsistent with the single submitted RAW event.",
        )
    return statistics


def _artifact_has_content(path: Path) -> bool:
    return path.is_file() and bool(path.read_bytes().strip())


def _mismatch_detail(expected: dict[str, object], actual: dict[str, object]) -> str:
    missing = sorted(expected.keys() - actual.keys())
    unexpected = sorted(actual.keys() - expected.keys())
    different = sorted(
        key for key in expected.keys() & actual.keys() if not same_value(expected[key], actual[key])
    )
    return (
        "Exact non-automatic event mismatch; "
        f"missing={missing}, unexpected={unexpected}, different={different}."
    )


class MpAcceptanceAdapter:
    """Execute real normalizer-cli differentials while keeping MP import acceptance unavailable.

    The injected runner is a unit-test seam. A caller-provided fake is not vendor evidence and
    cannot make this adapter report full external acceptance as passed: MP import is not implemented.
    """

    def __init__(self, *, runner: ProcessRunner | None = None) -> None:
        self._runner = runner or _default_runner

    def run(self, bundle: RuleBundle, environment: MpAcceptanceEnvironment) -> MpAcceptanceRun:
        """Materialize an in-memory graph when supplied, then execute the differential."""
        if environment.formulas_graph_bytes is None:
            return self._run_with_materialized_graph(bundle, environment)
        with tempfile.TemporaryDirectory(prefix="rule-orchestration-graph-") as temporary:
            graph_path = Path(temporary) / "formulas_graph.json"
            graph_path.write_bytes(environment.formulas_graph_bytes)
            return self._run_with_materialized_graph(
                bundle,
                replace(environment, formulas_graph=graph_path),
            )

    def _run_with_materialized_graph(self, bundle: RuleBundle, environment: MpAcceptanceEnvironment) -> MpAcceptanceRun:
        """Run one process per evidence case, or return explicit acceptance_unavailable."""
        current = bundle.identified()
        graph_hash = ""
        normalizer_cli = ""
        knowledge_base = ""
        processes_started = 0

        def finish(
            state: AcceptanceStatus,
            differential: DifferentialStatus,
            detail: str,
            cases: Sequence[MpAcceptanceCase] = (),
            taxonomy_hash: str = "",
        ) -> MpAcceptanceRun:
            report = MpAcceptanceReport(
                state=state,
                differential=differential,
                mp_import="not_run",
                detail=detail,
                spec_hash=current.spec.content_hash,
                evidence_hash=current.spec.evidence_hash,
                taxonomy_reference_hash=taxonomy_hash,
                formulas_graph_sha256=graph_hash,
                normalizer_cli=normalizer_cli,
                knowledge_base=knowledge_base,
                vendor_confirmed_evidence=current.spec.evidence.provenance.vendor_confirmed,
                processes_started=processes_started,
                cases=list(cases),
            )
            external_state = "unavailable" if state == "acceptance_unavailable" else "failed"
            try:
                updated = RuleController.record_external(
                    current,
                    "mp_siem_28.0",
                    external_state,
                    detail=detail,
                )
            except ValueError as error:
                if not str(error).startswith("target_provenance_stale:"):
                    raise
                updated = current
            return MpAcceptanceRun(report=report, bundle=updated)

        if (
            isinstance(environment.timeout_seconds, bool)
            or not math.isfinite(environment.timeout_seconds)
            or environment.timeout_seconds <= 0
        ):
            return finish(
                "acceptance_unavailable",
                "not_run",
                "Acceptance unavailable: timeout_seconds must be a finite positive number.",
            )

        if environment.normalizer_cli is None:
            return finish(
                "acceptance_unavailable",
                "not_run",
                "Acceptance unavailable: normalizer-cli was not supplied.",
            )
        executable = _resolve_executable(environment.normalizer_cli)
        if executable is None:
            return finish(
                "acceptance_unavailable",
                "not_run",
                "Acceptance unavailable: normalizer-cli is absent or is not an executable file.",
            )
        normalizer_cli = os.fspath(executable)

        if environment.formulas_graph is None:
            return finish(
                "acceptance_unavailable",
                "not_run",
                "Acceptance unavailable: a prebuilt formulas_graph.json was not supplied.",
            )
        graph = Path(environment.formulas_graph)
        if not graph.is_file():
            return finish(
                "acceptance_unavailable",
                "not_run",
                "Acceptance unavailable: the supplied formulas_graph.json is absent or is not a file.",
            )
        try:
            graph_hash = _sha256(graph)
        except OSError:
            return finish(
                "acceptance_unavailable",
                "not_run",
                "Acceptance unavailable: formulas_graph.json could not be read and hashed.",
            )

        if environment.knowledge_base is None:
            return finish(
                "acceptance_unavailable",
                "not_run",
                "Acceptance unavailable: the KB used to build the graph was not supplied.",
            )
        kb = Path(environment.knowledge_base)
        if not kb.exists():
            return finish(
                "acceptance_unavailable",
                "not_run",
                "Acceptance unavailable: the supplied KB path does not exist.",
            )
        knowledge_base = os.fspath(kb)

        if environment.sdk_library_dir is None:
            return finish(
                "acceptance_unavailable",
                "not_run",
                "Acceptance unavailable: the directory containing the required ICU libraries was not supplied.",
            )
        library_dir = Path(environment.sdk_library_dir)
        missing_libraries = [name for name in _REQUIRED_SDK_LIBRARIES if not (library_dir / name).is_file()]
        if missing_libraries:
            try:
                version = self._runner(
                    [normalizer_cli, "--version"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=environment.timeout_seconds,
                    check=False,
                    shell=False,
                    text=False,
                )
            except Exception:
                return finish(
                    "acceptance_unavailable",
                    "not_run",
                    f"Acceptance unavailable: required SDK libraries are absent: {missing_libraries}; "
                    "the self-contained normalizer-cli could not start.",
                )
            if version.returncode != 0:
                return finish(
                    "acceptance_unavailable",
                    "not_run",
                    f"Acceptance unavailable: required SDK libraries are absent: {missing_libraries}; "
                    "the self-contained normalizer-cli could not start.",
                )

        if environment.taxonomy is None:
            return finish(
                "acceptance_unavailable",
                "not_run",
                "Acceptance unavailable: the exact MP SIEM 28.0 taxonomy was not supplied.",
            )
        taxonomy = environment.taxonomy.identified()
        taxonomy_hash = taxonomy.content_hash
        mp = current.target("mp_siem_28.0")
        if not isinstance(mp, MpSiemVariant):
            return finish(
                "acceptance_unavailable",
                "not_run",
                "Acceptance unavailable: the bundle has no MP SIEM 28.0 target.",
                taxonomy_hash=taxonomy_hash,
            )
        if taxonomy.taxonomy != COORDINATED_MP_TAXONOMY or mp.taxonomy_reference_hash != taxonomy_hash:
            return finish(
                "acceptance_unavailable",
                "not_run",
                "Acceptance unavailable: the supplied taxonomy does not match the MP variant content hash.",
                taxonomy_hash=taxonomy_hash,
            )
        if mp.states.validation.state != "passed":
            return finish(
                "acceptance_unavailable",
                "not_run",
                "Acceptance unavailable: static MP validation has not passed for the current artifact.",
                taxonomy_hash=taxonomy_hash,
            )
        if mp.expected_unsupported:
            unsupported = set(mp.expected_unsupported)
            cases = [
                MpAcceptanceCase(
                    case_id=case.case_id,
                    kind=case.kind,
                    status="acceptance_unavailable",
                    detail="Current MP lowering cannot preserve this Native evidence outcome.",
                )
                for case in current.spec.evidence.cases
                if case.case_id in unsupported
            ]
            return finish(
                "acceptance_unavailable",
                "not_run",
                f"Acceptance unavailable: unsupported Native evidence outcomes: {sorted(unsupported)}.",
                cases,
                taxonomy_hash,
            )
        try:
            render_mp_formula(current)
        except ValueError as error:
            return finish(
                "acceptance_unavailable",
                "not_run",
                f"Acceptance unavailable: the current MP artifact is not ready: {error}.",
                taxonomy_hash=taxonomy_hash,
            )

        for case in current.spec.evidence.cases:
            if "\n" in case.raw or "\r" in case.raw:
                return finish(
                    "acceptance_unavailable",
                    "not_run",
                    f"Acceptance unavailable: RAW case {case.case_id!r} contains a line break; "
                    "one physical input line cannot represent it without an undocumented encoding.",
                    taxonomy_hash=taxonomy_hash,
                )

        try:
            native_candidate = NativeBackend.lower(current.spec, taxonomy)
            native_replay = NativeBackend.replay(native_candidate, current.spec)
        except NativeLoweringError as error:
            return finish(
                "acceptance_unavailable",
                "not_run",
                f"Acceptance unavailable: exact Native comparison expectations cannot be built: {error.code}.",
                taxonomy_hash=taxonomy_hash,
            )
        if not native_replay.ok:
            return finish(
                "acceptance_unavailable",
                "not_run",
                "Acceptance unavailable: Native replay did not establish exact comparison expectations.",
                taxonomy_hash=taxonomy_hash,
            )
        native_cases = {case.case_id: case for case in native_replay.cases}
        expected_outcomes: dict[str, tuple[bool, dict[str, object] | None]] = {}
        custom_outcomes = bool(mp.expected_events or mp.expected_rejections)
        for case in current.spec.evidence.cases:
            if case.case_id in mp.expected_events:
                expected_outcomes[case.case_id] = (True, mp.expected_events[case.case_id])
                continue
            if case.case_id in mp.expected_rejections:
                expected_outcomes[case.case_id] = (False, None)
                continue
            if custom_outcomes:
                return finish(
                    "acceptance_unavailable",
                    "not_run",
                    f"Acceptance unavailable: no MP-specific outcome is declared for {case.case_id!r}.",
                    taxonomy_hash=taxonomy_hash,
                )
            native_case = native_cases.get(case.case_id)
            if isinstance(case, PositiveEvidenceCase):
                if native_case is None or native_case.mapping is None or not native_case.mapping.ok:
                    return finish(
                        "acceptance_unavailable",
                        "not_run",
                        f"Acceptance unavailable: no exact target expectation exists for {case.case_id!r}.",
                        taxonomy_hash=taxonomy_hash,
                    )
                expected_outcomes[case.case_id] = (True, native_case.mapping.event)
            else:
                expected_outcomes[case.case_id] = (False, None)

        completed_cases: list[MpAcceptanceCase] = []
        try:
            with tempfile.TemporaryDirectory(prefix="rule-orchestration-mp-") as temporary:
                root = Path(temporary)
                for index, case in enumerate(current.spec.evidence.cases):
                    case_dir = root / f"case-{index}"
                    case_dir.mkdir()
                    raw_path = case_dir / "raw.txt"
                    normalized_path = case_dir / "normalized.json"
                    not_normalized_path = case_dir / "not-normalized.json"
                    raw_path.write_bytes(case.raw.encode("utf-8") + b"\n")
                    command = [
                        normalizer_cli,
                        "--raw",
                        "--mime=text/plain",
                        "--stat",
                        f"--not-norm={not_normalized_path}",
                        os.fspath(graph),
                    ]
                    processes_started += 1
                    try:
                        with raw_path.open("rb") as stdin, normalized_path.open("xb") as stdout:
                            completed = self._runner(
                                command,
                                stdin=stdin,
                                stdout=stdout,
                                stderr=subprocess.PIPE,
                                timeout=environment.timeout_seconds,
                                check=False,
                                shell=False,
                                text=False,
                            )
                    except subprocess.TimeoutExpired:
                        timed_out = MpAcceptanceCase(
                            case_id=case.case_id,
                            kind=case.kind,
                            status="acceptance_unavailable",
                            detail="normalizer-cli exceeded the caller-supplied timeout.",
                        )
                        return finish(
                            "acceptance_unavailable",
                            "not_run",
                            "Acceptance unavailable: normalizer-cli timed out; no differential verdict was derived.",
                            [*completed_cases, timed_out],
                            taxonomy_hash,
                        )
                    except OSError as error:
                        unavailable = MpAcceptanceCase(
                            case_id=case.case_id,
                            kind=case.kind,
                            status="acceptance_unavailable",
                            detail=f"normalizer-cli could not be executed: {type(error).__name__}.",
                        )
                        return finish(
                            "acceptance_unavailable",
                            "not_run",
                            "Acceptance unavailable: normalizer-cli execution failed before a verdict was available.",
                            [*completed_cases, unavailable],
                            taxonomy_hash,
                        )
                    if completed.returncode != 0:
                        failed = MpAcceptanceCase(
                            case_id=case.case_id,
                            kind=case.kind,
                            status="failed",
                            detail=f"normalizer-cli exited with status {completed.returncode}.",
                        )
                        return finish(
                            "failed",
                            "failed",
                            "MP normalizer differential failed because normalizer-cli returned a nonzero exit status.",
                            [*completed_cases, failed],
                            taxonomy_hash,
                        )

                    expect_normalized, expected_event = expected_outcomes[case.case_id]
                    observed = self._evaluate_case(
                        case,
                        expect_normalized,
                        expected_event,
                        taxonomy,
                        normalized_path,
                        not_normalized_path,
                        completed.stderr,
                    )
                    completed_cases.append(observed)
                    if observed.status in {"mp_acceptance_invalid_output", "mp_acceptance_unsupported_output"}:
                        output_status: Literal["mp_acceptance_invalid_output", "mp_acceptance_unsupported_output"] = (
                            "mp_acceptance_invalid_output" if observed.status == "mp_acceptance_invalid_output" else "mp_acceptance_unsupported_output"
                        )
                        return finish(
                            "acceptance_unavailable",
                            output_status,
                            f"Acceptance unavailable: {observed.detail}",
                            completed_cases,
                            taxonomy_hash,
                        )
        except OSError as error:
            return finish(
                "acceptance_unavailable",
                "not_run",
                f"Acceptance unavailable: safe temporary-file handling failed: {type(error).__name__}.",
                completed_cases,
                taxonomy_hash,
            )

        if any(case.status == "failed" for case in completed_cases):
            return finish(
                "failed",
                "failed",
                "MP normalizer differential failed on at least one exact positive/negative comparison; MP import was not run.",
                completed_cases,
                taxonomy_hash,
            )
        return finish(
            "acceptance_unavailable",
            "passed",
            "The supplied graph passed the real-process normalizer differential comparisons, but MP import was not run; "
            "full external acceptance remains unavailable. The graph/KB association and vendor coverage are not proven.",
            completed_cases,
            taxonomy_hash,
        )

    @staticmethod
    def _evaluate_case(
        case: EvidenceCase,
        expect_normalized: bool,
        expected_event: dict[str, object] | None,
        taxonomy: TaxonomySnapshot,
        normalized_path: Path,
        not_normalized_path: Path,
        stderr: bytes | str | None,
    ) -> MpAcceptanceCase:
        try:
            statistics = _parse_statistics(stderr)
            if expect_normalized:
                if statistics.normalized == 0:
                    return MpAcceptanceCase(
                        case_id=case.case_id,
                        kind=case.kind,
                        status="failed",
                        detail="Positive RAW was reported as not normalized.",
                        expected_event=expected_event,
                    )
                if not_normalized_path.exists() and _artifact_has_content(not_normalized_path):
                    raise _OutputContractError(
                        "mp_acceptance_invalid_output",
                        "Statistics report no failures but the not-normalized artifact is non-empty.",
                    )
                actual = _parse_single_event(normalized_path)
                definitions = {field.name: field for field in taxonomy.fields}
                unknown = sorted(key for key in actual if key not in definitions)
                if unknown:
                    raise _OutputContractError(
                        "mp_acceptance_unsupported_output",
                        f"Normalized event contains fields absent from the pinned taxonomy: {unknown}.",
                    )
                actual_nonautomatic = {
                    key: value for key, value in actual.items() if not definitions[key].automatic
                }
                if expected_event is None:
                    raise _OutputContractError(
                        "mp_acceptance_invalid_output",
                        "An exact positive target expectation was not supplied to the comparison.",
                    )
                if not same_value(actual_nonautomatic, expected_event):
                    return MpAcceptanceCase(
                        case_id=case.case_id,
                        kind=case.kind,
                        status="failed",
                        detail=_mismatch_detail(expected_event, actual_nonautomatic),
                        expected_event=expected_event,
                        actual_event=actual_nonautomatic,
                    )
                return MpAcceptanceCase(
                    case_id=case.case_id,
                    kind=case.kind,
                    status="passed",
                    detail="One JSON event matched every non-automatic field exactly; automatic fields were excluded.",
                    expected_event=expected_event,
                    actual_event=actual_nonautomatic,
                )

            if statistics.normalized == 1:
                return MpAcceptanceCase(
                    case_id=case.case_id,
                    kind=case.kind,
                    status="failed",
                    detail="Negative RAW was reported as normalized.",
                )
            if normalized_path.read_bytes().strip():
                raise _OutputContractError(
                    "mp_acceptance_invalid_output",
                    "Statistics report no normalized event but normalized stdout is non-empty.",
                )
            if not _artifact_has_content(not_normalized_path):
                raise _OutputContractError(
                    "mp_acceptance_invalid_output",
                    "Statistics report one not-normalized event but its artifact is absent or empty.",
                )
            return MpAcceptanceCase(
                case_id=case.case_id,
                kind=case.kind,
                status="passed",
                detail="Negative RAW was rejected by statistics and a non-empty not-normalized artifact.",
            )
        except _OutputContractError as error:
            return MpAcceptanceCase(
                case_id=case.case_id,
                kind=case.kind,
                status=error.status,
                detail=error.detail,
                expected_event=expected_event,
            )
