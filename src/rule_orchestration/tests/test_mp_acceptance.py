"""Fake-process unit tests only: nothing here is real MP execution, import or vendor acceptance evidence."""

from collections.abc import Callable
from dataclasses import dataclass, replace
import hashlib
import json
import math
from pathlib import Path
import subprocess

import pytest

from rule_orchestration.domain.models.bundle import RuleBundle
from rule_orchestration.services.controller import RuleController
from rule_orchestration.services.mp_acceptance import (
    MpAcceptanceAdapter,
    MpAcceptanceEnvironment,
)
from rule_orchestration.services.mp_siem import MpSiemBackend
from rule_orchestration.services.native import NativeBackend, load_mp_siem_28_taxonomy
from rule_orchestration.engine.mp_siem import expected_mp_unsupported
from taxonomy_agent.domain.models.taxonomy import TaxonomySnapshot


@dataclass(frozen=True)
class _FakeResult:
    stdout: bytes = b""
    stderr: bytes = b""
    not_normalized: bytes | None = None
    returncode: int = 0


@dataclass(frozen=True)
class _Call:
    command: list[str]
    raw: str
    raw_path: Path
    normalized_path: Path
    not_normalized_path: Path
    timeout: float


class _FakeRunner:
    def __init__(self, handler: Callable[[str], _FakeResult]) -> None:
        self._handler = handler
        self.calls: list[_Call] = []

    def __call__(self, command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        stdin = kwargs["stdin"]
        stdout = kwargs["stdout"]
        assert hasattr(stdin, "read") and hasattr(stdout, "write")
        raw = stdin.read().decode("utf-8").removesuffix("\n")  # type: ignore[union-attr]
        not_normalized_path = Path(next(item for item in command if item.startswith("--not-norm=")).split("=", 1)[1])
        self.calls.append(_Call(
            command=list(command),
            raw=raw,
            raw_path=Path(stdin.name),  # type: ignore[union-attr]
            normalized_path=Path(stdout.name),  # type: ignore[union-attr]
            not_normalized_path=not_normalized_path,
            timeout=kwargs["timeout"],  # type: ignore[arg-type]
        ))
        result = self._handler(raw)
        stdout.write(result.stdout)  # type: ignore[union-attr]
        if result.not_normalized is not None:
            not_normalized_path.write_bytes(result.not_normalized)
        return subprocess.CompletedProcess(command, result.returncode, stderr=result.stderr)


class _NoRunner:
    def __call__(self, *_args: object, **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        raise AssertionError("normalizer-cli must not run for this unavailable precondition")


def _normalized_stats() -> bytes:
    return b"Normalized: 1 (100.00%)\nNot normalized: 0 (0.00%)\nTotal: 1\n"


def _not_normalized_stats() -> bytes:
    return b"Normalized: 0 (0.00%)\nNot normalized: 1 (100.00%)\nTotal: 1\n"


def _environment(tmp_path: Path, taxonomy: TaxonomySnapshot) -> MpAcceptanceEnvironment:
    executable = tmp_path / "normalizer-cli"
    executable.write_bytes(b"test placeholder; never executed")
    graph = tmp_path / "formulas_graph.json"
    graph.write_text('{"prebuilt":true}\n', encoding="utf-8")
    knowledge_base = tmp_path / "knowledge-base"
    knowledge_base.mkdir()
    sdk = tmp_path / "sdk"
    sdk.mkdir()
    (sdk / "icudt55.dll").write_bytes(b"test placeholder")
    (sdk / "icuuc55.dll").write_bytes(b"test placeholder")
    return MpAcceptanceEnvironment(
        normalizer_cli=executable,
        formulas_graph=graph,
        knowledge_base=knowledge_base,
        sdk_library_dir=sdk,
        taxonomy=taxonomy,
        timeout_seconds=2.5,
    )


def _successful_handler(bundle: RuleBundle, taxonomy: TaxonomySnapshot) -> Callable[[str], _FakeResult]:
    native = NativeBackend.replay(NativeBackend.lower(bundle.spec, taxonomy), bundle.spec)
    mp = bundle.target("mp_siem_28.0")
    expected_by_raw = {}
    for evidence in bundle.spec.evidence.cases:
        if evidence.case_id in mp.expected_events:
            expected_by_raw[evidence.raw] = mp.expected_events[evidence.case_id]
        elif evidence.kind == "positive":
            expected_by_raw[evidence.raw] = next(
                case for case in native.cases if case.case_id == evidence.case_id
            ).mapping.event
    negative_raw = (
        {case.raw for case in bundle.spec.evidence.cases if case.kind == "negative"}
        if not mp.expected_rejections
        else {case.raw for case in bundle.spec.evidence.cases if case.case_id in mp.expected_rejections}
    )

    def handle(raw: str) -> _FakeResult:
        if raw in expected_by_raw:
            event = {
                **expected_by_raw[raw],
                "uuid": "00000000-0000-0000-0000-000000000001",
                "event_src.host": "automatic-value-is-not-compared",
                "taxonomy_version": "automatic-test-version",
                "normalized": True,
            }
            return _FakeResult(
                stdout=json.dumps(event).encode("utf-8") + b"\n",
                stderr=_normalized_stats(),
                not_normalized=b"",
            )
        assert raw in negative_raw
        return _FakeResult(
            stderr=_not_normalized_stats(),
            not_normalized=b'{"schema":"deliberately-not-assumed"}\n',
        )

    return handle


@pytest.fixture
def bundle() -> RuleBundle:
    """Process tests use the evidence subset whose Native semantics MP can preserve."""
    from rule_orchestration.services.rubackup import synthetic_rubackup_603_bundle

    initial = synthetic_rubackup_603_bundle()
    unsupported = set(expected_mp_unsupported(initial.spec))
    evidence = initial.spec.evidence.model_copy(update={
        "cases": [case for case in initial.spec.evidence.cases if case.case_id not in unsupported],
        "content_hash": "",
    }).identified()
    spec = initial.spec.model_copy(update={
        "evidence": evidence,
        "evidence_hash": "",
        "content_hash": "",
    }).identified()
    return MpSiemBackend.run(RuleController.create_bundle(spec), load_mp_siem_28_taxonomy()).bundle


def test_missing_environment_inputs_are_explicitly_acceptance_unavailable(
    tmp_path: Path,
    bundle: RuleBundle,
) -> None:
    taxonomy = load_mp_siem_28_taxonomy()
    environment = _environment(tmp_path, taxonomy)
    cases = [
        (replace(environment, normalizer_cli=None), "normalizer-cli was not supplied"),
        (replace(environment, formulas_graph=None), "formulas_graph.json was not supplied"),
        (replace(environment, knowledge_base=None), "KB used to build the graph was not supplied"),
        (replace(environment, sdk_library_dir=None), "required ICU libraries was not supplied"),
        (replace(environment, taxonomy=None), "taxonomy was not supplied"),
    ]

    for candidate, diagnostic in cases:
        run = MpAcceptanceAdapter(runner=_NoRunner()).run(bundle, candidate)  # type: ignore[arg-type]
        assert run.report.state == "acceptance_unavailable"
        assert run.report.differential == "not_run"
        assert run.report.mp_import == "not_run"
        assert run.report.processes_started == 0
        assert diagnostic in run.report.detail
        assert run.bundle.target("mp_siem_28.0").states.external.state == "unavailable"


def test_absent_executable_graph_kb_and_sdk_library_never_invoke_a_process(
    tmp_path: Path,
    bundle: RuleBundle,
) -> None:
    taxonomy = load_mp_siem_28_taxonomy()
    environment = _environment(tmp_path, taxonomy)
    checks = [
        replace(environment, normalizer_cli=tmp_path / "absent-cli"),
        replace(environment, formulas_graph=tmp_path / "absent-graph.json"),
        replace(environment, knowledge_base=tmp_path / "absent-kb"),
    ]
    for candidate in checks:
        run = MpAcceptanceAdapter(runner=_NoRunner()).run(bundle, candidate)  # type: ignore[arg-type]
        assert run.report.state == "acceptance_unavailable"
        assert run.report.processes_started == 0

    Path(environment.sdk_library_dir, "icudt55.dll").unlink()  # type: ignore[arg-type]
    run = MpAcceptanceAdapter(runner=_NoRunner()).run(bundle, environment)  # type: ignore[arg-type]
    assert run.report.state == "acceptance_unavailable"
    assert "icudt55.dll" in run.report.detail


def test_pending_static_validation_cannot_be_promoted_by_a_process_runner(
    tmp_path: Path,
) -> None:
    taxonomy = load_mp_siem_28_taxonomy()
    from rule_orchestration.services.rubackup import synthetic_rubackup_603_spec

    pending = RuleController.create_bundle(
        synthetic_rubackup_603_spec(),
        mp_taxonomy_hash=taxonomy.content_hash,
    )
    run = MpAcceptanceAdapter(runner=_NoRunner()).run(pending, _environment(tmp_path, taxonomy))  # type: ignore[arg-type]

    assert run.report.state == "acceptance_unavailable"
    assert run.report.processes_started == 0
    assert "static MP validation has not passed" in run.report.detail
    assert run.bundle.target("mp_siem_28.0").states.external.state == "unavailable"


@pytest.mark.parametrize("timeout", [0, -1, math.inf, math.nan])
def test_invalid_timeout_is_unavailable_before_execution(
    timeout: float,
    tmp_path: Path,
    bundle: RuleBundle,
) -> None:
    taxonomy = load_mp_siem_28_taxonomy()
    environment = replace(_environment(tmp_path, taxonomy), timeout_seconds=timeout)
    run = MpAcceptanceAdapter(runner=_NoRunner()).run(bundle, environment)  # type: ignore[arg-type]
    assert run.report.state == "acceptance_unavailable"
    assert run.report.processes_started == 0


def test_unsupported_native_outcomes_block_differential_before_any_process(tmp_path: Path) -> None:
    from rule_orchestration.services.rubackup import synthetic_rubackup_603_bundle

    bundle = synthetic_rubackup_603_bundle()
    taxonomy = load_mp_siem_28_taxonomy()
    run = MpAcceptanceAdapter(runner=_NoRunner()).run(bundle, _environment(tmp_path, taxonomy))  # type: ignore[arg-type]

    assert run.report.state == "acceptance_unavailable"
    assert run.report.differential == "not_run"
    assert run.report.processes_started == 0
    assert {case.case_id for case in run.report.cases} == {
        "ipv6_naive_timestamp_with_context",
        "reject_invalid_source_ip",
    }
    assert all(case.status == "acceptance_unavailable" for case in run.report.cases)
    assert run.bundle.target("mp_siem_28.0").states.replay.state == "pending"


def test_fake_all_case_match_checks_command_cleanup_and_still_does_not_claim_acceptance(
    tmp_path: Path,
    bundle: RuleBundle,
) -> None:
    taxonomy = load_mp_siem_28_taxonomy()
    environment = _environment(tmp_path, taxonomy)
    runner = _FakeRunner(_successful_handler(bundle, taxonomy))

    run = MpAcceptanceAdapter(runner=runner).run(bundle, environment)  # type: ignore[arg-type]

    assert run.report.state == "acceptance_unavailable"
    assert run.report.differential == "passed"
    assert run.report.mp_import == "not_run"
    assert run.report.vendor_confirmed_evidence is False
    assert run.report.processes_started == len(bundle.spec.evidence.cases)
    assert len(run.report.cases) == len(bundle.spec.evidence.cases)
    assert all(case.status == "passed" for case in run.report.cases)
    assert run.bundle.target("mp_siem_28.0").states.external.state == "unavailable"
    assert run.bundle.target("mp_siem_28.0").states.replay.state == "pending"
    assert run.bundle.target("native") == bundle.target("native")
    assert run.report.formulas_graph_sha256 == hashlib.sha256(
        Path(environment.formulas_graph).read_bytes()  # type: ignore[arg-type]
    ).hexdigest()

    graph = str(Path(environment.formulas_graph))  # type: ignore[arg-type]
    for call in runner.calls:
        assert call.command[1:5] == [
            "--raw",
            "--mime=text/plain",
            "--stat",
            f"--not-norm={call.not_normalized_path}",
        ]
        assert call.command[5] == graph
        assert call.timeout == 2.5
        assert call.raw in {case.raw for case in bundle.spec.evidence.cases}
        assert not call.raw_path.exists()
        assert not call.normalized_path.exists()
        assert not call.not_normalized_path.exists()


def test_in_memory_graph_bytes_are_materialized_and_cleaned_up(
    tmp_path: Path,
    bundle: RuleBundle,
) -> None:
    taxonomy = load_mp_siem_28_taxonomy()
    graph_bytes = b'{"prebuilt":true}\n'
    environment = replace(
        _environment(tmp_path, taxonomy),
        formulas_graph=None,
        formulas_graph_bytes=graph_bytes,
    )
    runner = _FakeRunner(_successful_handler(bundle, taxonomy))

    run = MpAcceptanceAdapter(runner=runner).run(bundle, environment)  # type: ignore[arg-type]

    assert run.report.differential == "passed"
    assert run.report.formulas_graph_sha256 == hashlib.sha256(graph_bytes).hexdigest()
    for call in runner.calls:
        graph_path = Path(call.command[5])
        assert graph_path.exists() is False


def test_fake_exact_comparison_rejects_changed_and_extra_nonautomatic_fields(
    tmp_path: Path,
    bundle: RuleBundle,
) -> None:
    taxonomy = load_mp_siem_28_taxonomy()
    successful = _successful_handler(bundle, taxonomy)
    changed = False

    def mismatch(raw: str) -> _FakeResult:
        nonlocal changed
        result = successful(raw)
        if not changed and result.stdout:
            changed = True
            event = json.loads(result.stdout)
            event["msgid"] = 603
            event["datafield1"] = "unexpected non-automatic value"
            return replace(result, stdout=json.dumps(event).encode("utf-8"))
        return result

    runner = _FakeRunner(mismatch)
    run = MpAcceptanceAdapter(runner=runner).run(bundle, _environment(tmp_path, taxonomy))  # type: ignore[arg-type]

    assert run.report.state == "failed"
    assert run.report.differential == "failed"
    failed = next(case for case in run.report.cases if case.status == "failed")
    assert "different=['msgid']" in failed.detail
    assert "unexpected=['datafield1']" in failed.detail
    assert run.bundle.target("mp_siem_28.0").states.external.state == "failed"
    assert run.bundle.target("mp_siem_28.0").states.replay.state == "pending"


def test_fake_negative_raw_normalized_is_a_differential_failure_not_acceptance(
    tmp_path: Path,
    bundle: RuleBundle,
) -> None:
    taxonomy = load_mp_siem_28_taxonomy()
    successful = _successful_handler(bundle, taxonomy)
    negative_raw = {
        case.raw
        for case in bundle.spec.evidence.cases
        if case.case_id in bundle.target("mp_siem_28.0").expected_rejections
    }

    def accepts_negative(raw: str) -> _FakeResult:
        if raw in negative_raw:
            return _FakeResult(stdout=b"{}\n", stderr=_normalized_stats())
        return successful(raw)

    run = MpAcceptanceAdapter(runner=_FakeRunner(accepts_negative)).run(  # type: ignore[arg-type]
        bundle,
        _environment(tmp_path, taxonomy),
    )

    assert run.report.state == "failed"
    assert run.report.differential == "failed"
    negatives = [case for case in run.report.cases if case.case_id in bundle.target("mp_siem_28.0").expected_rejections]
    assert len(negatives) == 2
    assert all(case.status == "failed" for case in negatives)
    assert all(case.detail == "Negative RAW was reported as normalized." for case in negatives)


def test_fake_negative_statistics_require_nonempty_not_normalized_artifact(
    tmp_path: Path,
    bundle: RuleBundle,
) -> None:
    taxonomy = load_mp_siem_28_taxonomy()
    successful = _successful_handler(bundle, taxonomy)
    negative_raw = {case.raw for case in bundle.spec.evidence.cases if case.kind == "negative"}

    def missing_artifact(raw: str) -> _FakeResult:
        if raw in negative_raw:
            return _FakeResult(stderr=_not_normalized_stats())
        return successful(raw)

    run = MpAcceptanceAdapter(runner=_FakeRunner(missing_artifact)).run(  # type: ignore[arg-type]
        bundle,
        _environment(tmp_path, taxonomy),
    )

    assert run.report.state == "acceptance_unavailable"
    assert run.report.differential == "mp_acceptance_invalid_output"
    assert run.report.cases[-1].status == "mp_acceptance_invalid_output"
    assert "absent or empty" in run.report.cases[-1].detail
    assert run.bundle.target("mp_siem_28.0").states.external.state == "unavailable"


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        (b"[{}]\n", "mp_acceptance_unsupported_output"),
        (b"{not json}\n", "mp_acceptance_invalid_output"),
        (b'{"msgid":"603","msgid":"604"}\n', "mp_acceptance_invalid_output"),
    ],
)
def test_fake_unknown_stdout_shape_fails_closed_without_guessing(
    stdout: bytes,
    expected: str,
    tmp_path: Path,
    bundle: RuleBundle,
) -> None:
    taxonomy = load_mp_siem_28_taxonomy()

    def mp_acceptance_invalid_output(_raw: str) -> _FakeResult:
        return _FakeResult(stdout=stdout, stderr=_normalized_stats())

    run = MpAcceptanceAdapter(runner=_FakeRunner(mp_acceptance_invalid_output)).run(  # type: ignore[arg-type]
        bundle,
        _environment(tmp_path, taxonomy),
    )

    assert run.report.state == "acceptance_unavailable"
    assert run.report.differential == expected
    assert run.report.cases[-1].status == expected
    assert run.bundle.target("mp_siem_28.0").states.external.state == "unavailable"


def test_fake_missing_statistics_is_mp_acceptance_invalid_output_not_a_pass(
    tmp_path: Path,
    bundle: RuleBundle,
) -> None:
    taxonomy = load_mp_siem_28_taxonomy()
    runner = _FakeRunner(lambda _raw: _FakeResult(stdout=b"{}\n", stderr=b"diagnostics only\n"))
    run = MpAcceptanceAdapter(runner=runner).run(bundle, _environment(tmp_path, taxonomy))  # type: ignore[arg-type]

    assert run.report.state == "acceptance_unavailable"
    assert run.report.differential == "mp_acceptance_invalid_output"
    assert run.report.processes_started == 1


def test_fake_nonzero_process_exit_is_failed_and_never_passed(
    tmp_path: Path,
    bundle: RuleBundle,
) -> None:
    taxonomy = load_mp_siem_28_taxonomy()
    runner = _FakeRunner(lambda _raw: _FakeResult(returncode=7))
    run = MpAcceptanceAdapter(runner=runner).run(bundle, _environment(tmp_path, taxonomy))  # type: ignore[arg-type]

    assert run.report.state == "failed"
    assert run.report.differential == "failed"
    assert run.report.cases[-1].status == "failed"
    assert "status 7" in run.report.cases[-1].detail
    assert run.bundle.target("mp_siem_28.0").states.external.state == "failed"


def test_fake_timeout_is_acceptance_unavailable_and_temp_files_are_cleaned(
    tmp_path: Path,
    bundle: RuleBundle,
) -> None:
    taxonomy = load_mp_siem_28_taxonomy()

    def timeout(_raw: str) -> _FakeResult:
        raise subprocess.TimeoutExpired(cmd="normalizer-cli", timeout=2.5)

    runner = _FakeRunner(timeout)
    run = MpAcceptanceAdapter(runner=runner).run(bundle, _environment(tmp_path, taxonomy))  # type: ignore[arg-type]

    assert run.report.state == "acceptance_unavailable"
    assert run.report.differential == "not_run"
    assert run.report.cases[-1].status == "acceptance_unavailable"
    assert run.bundle.target("mp_siem_28.0").states.external.state == "unavailable"
    assert not runner.calls[0].raw_path.exists()
    assert not runner.calls[0].normalized_path.exists()
    assert not runner.calls[0].not_normalized_path.exists()


def test_taxonomy_hash_mismatch_is_unavailable_before_native_or_mp_execution(
    tmp_path: Path,
    bundle: RuleBundle,
) -> None:
    wrong = load_mp_siem_28_taxonomy().model_copy(update={
        "taxonomy": "mp_siem_8.0",
        "content_hash": "",
    }).identified()
    run = MpAcceptanceAdapter(runner=_NoRunner()).run(bundle, _environment(tmp_path, wrong))  # type: ignore[arg-type]

    assert run.report.state == "acceptance_unavailable"
    assert run.report.processes_started == 0
    assert "does not match" in run.report.detail
    assert run.report.taxonomy_reference_hash == wrong.content_hash


def test_real_environment_can_be_constructed_from_validated_bundle_without_changing_validation(
    tmp_path: Path,
) -> None:
    """Construction/static setup only: this test does not invoke normalizer-cli or prove MP behavior."""
    taxonomy = load_mp_siem_28_taxonomy()
    from rule_orchestration.services.rubackup import synthetic_rubackup_603_spec

    initial = RuleController.create_bundle(synthetic_rubackup_603_spec())
    validated = MpSiemBackend.run(initial, taxonomy).bundle
    environment = _environment(tmp_path, taxonomy)
    run = MpAcceptanceAdapter(runner=_NoRunner()).run(  # type: ignore[arg-type]
        validated,
        replace(environment, formulas_graph=tmp_path / "missing.json"),
    )

    assert validated.target("mp_siem_28.0").states.validation.state == "passed"
    assert run.report.state == "acceptance_unavailable"
    assert run.bundle.target("mp_siem_28.0").states.validation.state == "passed"
    assert run.bundle.target("mp_siem_28.0").states.external.state == "unavailable"


def test_self_contained_normalizer_is_probed_when_icu_libraries_are_absent(
    tmp_path: Path,
    bundle: RuleBundle,
) -> None:
    taxonomy = load_mp_siem_28_taxonomy()
    environment = _environment(tmp_path, taxonomy)
    Path(environment.sdk_library_dir, "icudt55.dll").unlink()  # type: ignore[arg-type]
    Path(environment.sdk_library_dir, "icuuc55.dll").unlink()  # type: ignore[arg-type]
    delegate = _FakeRunner(_successful_handler(bundle, taxonomy))

    def runner(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        if command[-1] == "--version":
            return subprocess.CompletedProcess(command, 0, stdout=b"28.0.6218\n", stderr=b"")
        return delegate(command, **kwargs)

    run = MpAcceptanceAdapter(runner=runner).run(bundle, environment)  # type: ignore[arg-type]
    assert run.report.differential == "passed"
    assert run.report.state == "acceptance_unavailable"
