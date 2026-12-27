import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from pydantic import ValidationError

from mp_siem_sdk import MpEvidenceCase, MpGraphArtifact, MpSiemSdk, MpSiemSdkConfig
from mp_siem_sdk.services.config import config_from_env
from mp_siem_sdk.services.validate import _default_runner, _statistics


NORMALIZED_STATS = b"Normalized: 1 (100.00%)\nNot normalized: 0 (0.00%)\nTotal: 1\n"
REJECTED_STATS = b"Normalized: 0 (0.00%)\nNot normalized: 1 (100.00%)\nTotal: 1\n"


class Runner:
    def __init__(self, events=None, rejected=None):
        self.events = events or {"raw": {"value": "actual"}}
        self.rejected = rejected or set()
        self.commands = []
        self.kwargs = []
        self.rcc_calls = 0
        self.replay_calls = 0
        self.normalizer_stderr = None
        self.normalizer_returncode = 0
        self.timeout_stage = None

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        self.kwargs.append(kwargs)
        if command[0].endswith("rcc"):
            self.rcc_calls += 1
            if self.timeout_stage == "compile":
                raise subprocess.TimeoutExpired(command, kwargs["timeout"])
            output = next(Path(item.split("=", 1)[1]) for item in command if item.startswith("--output="))
            output.write_bytes(b'{"graph":true}')
            return subprocess.CompletedProcess(
                command,
                0,
                stdout=b"Build success\nwarning: macro is deprecated\nTotal warnings: 0\n",
                stderr=b"",
            )
        if "--trace" in command:
            if self.timeout_stage == "trace":
                raise subprocess.TimeoutExpired(command, kwargs["timeout"])
            raws = kwargs["stdin"].read().decode("utf-8").splitlines()
            if len(raws) > 1:
                trace = "".join(f"---#{index}---\nSUCCESS\n" for index in range(1, len(raws) + 1))
                return subprocess.CompletedProcess(command, 0, stdout=trace.encode(), stderr=b"")
            return subprocess.CompletedProcess(command, 0, stdout=b"trace: normalization path\n", stderr=b"")
        self.replay_calls += 1
        if self.timeout_stage == "replay":
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        raws = kwargs["stdin"].read().decode("utf-8").splitlines()
        not_normalized = next(Path(item.split("=", 1)[1]) for item in command if item.startswith("--not-norm="))
        if len(raws) == 1:
            raw = raws[0]
            if raw in self.rejected:
                not_normalized.write_text('{"raw":"rejected"}', encoding="utf-8")
                return subprocess.CompletedProcess(command, 0, stderr=self.normalizer_stderr or REJECTED_STATS)
            kwargs["stdout"].write(json.dumps(self.events[raw]).encode("utf-8"))
            return subprocess.CompletedProcess(
                command,
                self.normalizer_returncode,
                stderr=self.normalizer_stderr or NORMALIZED_STATS,
            )
        rejected_count = 0
        for raw in raws:
            if raw in self.rejected:
                rejected_count += 1
                with not_normalized.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({"body": raw}) + "\n")
                continue
            kwargs["stdout"].write(json.dumps({**self.events[raw], "body": raw}).encode() + b"\n")
        normalized_count = len(raws) - rejected_count
        stats = self.normalizer_stderr or (
            f"Normalized: {normalized_count} (0.00%)\n"
            f"Not normalized: {rejected_count} (0.00%)\nTotal: {len(raws)}\n"
        ).encode()
        return subprocess.CompletedProcess(command, self.normalizer_returncode, stderr=stats)


def make_config(tmp_path: Path, **changes) -> MpSiemSdkConfig:
    normalizer = tmp_path / "normalizer-cli"
    rcc = tmp_path / "rcc"
    normalizer.write_bytes(b"")
    rcc.write_bytes(b"")
    taxonomy = tmp_path / "taxonomy.json"
    taxonomy.write_text('{"time":{"auto":false},"uuid":{"auto":true},"body":{"auto":true}}', encoding="utf-8")
    values = {
        "normalizer_cli": normalizer,
        "rcc": rcc,
        "taxonomy": taxonomy,
        "knowledge_base": tmp_path,
        "process_retries": 0,
        "retry_backoff_seconds": 0,
    }
    values.update(changes)
    return MpSiemSdkConfig(**values)


def case(case_id="safe", raw="raw", **changes):
    return MpEvidenceCase(case_id=case_id, raw=raw, **changes)


def test_batch_uses_one_safe_process_and_duplicate_ids_are_rejected(tmp_path: Path) -> None:
    runner = Runner(events={"one": {"v": 1}, "two": {"v": 2}})
    sdk = MpSiemSdk(runner=runner)
    evidence = [case("../outside", "one"), case("folder/child", "two")]
    report = sdk.validate("formula", evidence, make_config(tmp_path))
    assert report.ok
    runtime_commands = [command for command in runner.commands[1:] if "--trace" not in command]
    assert len(runtime_commands) == 1
    batch_directory = Path(next(
        item.split("=", 1)[1] for item in runtime_commands[0] if item.startswith("--not-norm=")
    )).parent
    assert batch_directory.name == "batch"
    assert not (tmp_path / "outside").exists()

    duplicate = sdk.validate("formula", [case("same"), case("same")], make_config(tmp_path))
    assert duplicate.errors == ["mp_sdk_config_invalid:duplicate_case_id:same"]
    assert runner.rcc_calls == 1


def test_formula_raw_and_case_count_bounds_are_typed(tmp_path: Path) -> None:
    runner = Runner()
    sdk = MpSiemSdk(runner=runner)
    config = make_config(tmp_path, max_formula_bytes=3, max_raw_bytes=2, max_cases=1)
    too_large_formula = sdk.validate("four", [case()], config)
    assert too_large_formula.errors == ["mp_sdk_config_invalid:formula_too_large"]
    too_large_raw = sdk.validate("ok", [case(raw="abc")], config)
    assert too_large_raw.errors == ["mp_sdk_config_invalid:raw_too_large:safe"]
    too_many = sdk.validate("ok", [case("a", "a"), case("b", "b")], config)
    assert too_many.errors == ["mp_sdk_config_invalid:too_many_cases:1"]
    bad_formula_encoding = sdk.validate("\ud800", [case()], config)
    assert bad_formula_encoding.errors == ["mp_sdk_config_invalid:formula_encoding"]
    assert runner.commands == []


def test_compile_and_replay_timeouts_are_specific_and_bounded(tmp_path: Path) -> None:
    expired = MpSiemSdk(runner=Runner()).validate(
        "formula",
        [case()],
        make_config(tmp_path, overall_timeout_seconds=1e-12),
    )
    assert expired.errors == ["mp_sdk_timeout:overall"]
    assert expired.errors[0].split(":")[0] == "mp_sdk_timeout"

    runner = Runner()
    runner.timeout_stage = "compile"
    config = make_config(tmp_path, timeout_seconds=20, overall_timeout_seconds=7)
    compiled = MpSiemSdk(runner=runner).validate("formula", [case()], config)
    assert compiled.errors == ["mp_sdk_timeout:compile"]
    assert not compiled.graph_ok
    assert compiled.timings_ms["total"] >= 0
    assert runner.kwargs[0]["timeout"] <= 7

    runner = Runner()
    runner.timeout_stage = "replay"
    replayed = MpSiemSdk(runner=runner).validate("formula", [case()], config)
    assert replayed.errors == ["mp_sdk_timeout:replay:safe"]
    assert replayed.graph_ok and not replayed.replay_ok
    assert replayed.cases[0].status == "error"
    assert runner.kwargs[1]["timeout"] <= 7

    runner = Runner(rejected={"raw"})
    runner.timeout_stage = "trace"
    traced = MpSiemSdk(runner=runner).validate("formula", [case()], config)
    assert traced.errors == ["mp_sdk_timeout:trace:safe"]
    assert traced.cases[0].status == "error"


def test_transient_rcc_failure_retries_within_deadline(tmp_path: Path) -> None:
    class FlakyRcc(Runner):
        def __init__(self):
            super().__init__()
            self.failures = 1

        def __call__(self, command, **kwargs):
            if command[0].endswith("rcc") and self.failures:
                self.failures -= 1
                self.rcc_calls += 1
                self.commands.append(command)
                self.kwargs.append(kwargs)
                raise subprocess.TimeoutExpired(command, kwargs["timeout"])
            return super().__call__(command, **kwargs)

    runner = FlakyRcc()
    config = make_config(tmp_path, process_retries=2, retry_backoff_seconds=0)
    compiled = MpSiemSdk(runner=runner).compile_formula("formula", config)
    assert compiled.ok is True
    assert compiled.attempts == 2
    assert runner.rcc_calls == 2


def test_transient_normalizer_returncode_retries_official_replay(tmp_path: Path) -> None:
    class FlakyNormalizer(Runner):
        def __call__(self, command, **kwargs):
            result = super().__call__(command, **kwargs)
            if not command[0].endswith("rcc") and "--trace" not in command:
                self.normalizer_returncode = 0
            return result

    runner = FlakyNormalizer()
    runner.normalizer_returncode = 7
    sdk = MpSiemSdk(runner=runner)
    config = make_config(tmp_path, process_retries=2, retry_backoff_seconds=0)
    compiled = sdk.compile_formula("formula", config)
    assert compiled.artifact is not None
    replayed = sdk.replay(compiled.artifact, [case()], config)
    assert replayed.ok is True
    assert replayed.attempts == 2
    assert replayed.cases[0].status == "normalized"
    assert runner.replay_calls == 2


def test_formula_and_semantic_failures_are_not_retried(tmp_path: Path) -> None:
    class RejectedRcc(Runner):
        def __call__(self, command, **kwargs):
            if command[0].endswith("rcc"):
                self.rcc_calls += 1
                return subprocess.CompletedProcess(command, 3, stdout=b"invalid formula", stderr=b"")
            return super().__call__(command, **kwargs)

    runner = RejectedRcc()
    config = make_config(tmp_path, process_retries=2, retry_backoff_seconds=0)
    compiled = MpSiemSdk(runner=runner).compile_formula("formula", config)
    assert compiled.ok is False
    assert compiled.errors == ["mp_sdk_rcc_failed:3"]
    assert compiled.attempts == 1
    assert runner.rcc_calls == 1

    runner = Runner(rejected={"raw"})
    report = MpSiemSdk(runner=runner).validate("formula", [case()], config)
    assert report.ok is False
    assert report.errors == ["mp_sdk_expected_normalized"]
    assert report.attempts == {}
    assert runner.replay_calls == 1


def test_default_runner_bounds_live_output_and_preserves_trailing_statistics() -> None:
    script = (
        "import sys; sys.stderr.write('x' * 100000 + "
        "'\\nNormalized: 1 (100.00%)\\nNot normalized: 0 (0.00%)\\nTotal: 1\\n')"
    )
    completed = _default_runner(
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=10,
        check=False,
    )
    assert completed.returncode == 0
    assert completed.stderr is not None and len(completed.stderr) < 81_000
    assert b"mp_sdk_process_output_truncated" in (completed.stderr or b"")
    assert _statistics(completed.stderr)["normalized"] == 1


def test_normalized_success_skips_extra_trace_process(tmp_path: Path) -> None:
    runner = Runner()
    report = MpSiemSdk(runner=runner).validate("formula", [case()], make_config(tmp_path))
    assert report.ok
    assert all("--trace" not in command for command in runner.commands[1:])
    assert runner.replay_calls == 1


def test_batch_replay_preserves_case_order_and_uses_single_process(tmp_path: Path) -> None:
    runner = Runner(
        events={"one": {"v": 1}, "two": {"v": 2}, "three": {"v": 3}},
        rejected={"two"},
    )
    sdk = MpSiemSdk(runner=runner)
    config = make_config(tmp_path)
    compiled = sdk.compile_formula("formula", config)
    assert compiled.artifact is not None
    evidence = [case("first", "one"), case("second", "two"), case("third", "three")]

    replayed = sdk.replay(compiled.artifact, evidence, config)

    assert replayed.ok
    assert runner.replay_calls == 1
    assert [item.case_id for item in replayed.cases] == ["first", "second", "third"]
    assert [item.status for item in replayed.cases] == ["normalized", "rejected", "normalized"]
    assert [item.actual_event for item in replayed.cases] == [{"v": 1}, None, {"v": 3}]
    assert len([command for command in runner.commands if "--trace" in command]) == 1


def test_inconsistent_batch_output_falls_back_to_isolated_cases(tmp_path: Path) -> None:
    class BrokenBatchRunner(Runner):
        def __call__(self, command, **kwargs):
            if not command[0].endswith("rcc") and "--trace" not in command:
                raws = kwargs["stdin"].read().decode("utf-8").splitlines()
                if len(raws) > 1:
                    self.replay_calls += 1
                    kwargs["stdout"].write(b'{"body":"one","v":1}\n')
                    return subprocess.CompletedProcess(
                        command,
                        0,
                        stderr=b"Normalized: 3 (100.00%)\nNot normalized: 0 (0.00%)\nTotal: 3\n",
                    )
                kwargs["stdin"] = io.BytesIO(("\n".join(raws) + "\n").encode())
            return super().__call__(command, **kwargs)

    runner = BrokenBatchRunner(events={"one": {"v": 1}, "two": {"v": 2}, "three": {"v": 3}})
    sdk = MpSiemSdk(runner=runner)
    config = make_config(tmp_path)
    compiled = sdk.compile_formula("formula", config)
    assert compiled.artifact is not None
    evidence = [case("first", "one"), case("second", "two"), case("third", "three")]

    replayed = sdk.replay(compiled.artifact, evidence, config)

    assert replayed.ok
    assert runner.replay_calls == 4
    assert [item.status for item in replayed.cases] == ["normalized"] * 3
    assert [item.actual_event for item in replayed.cases] == [{"v": 1}, {"v": 2}, {"v": 3}]


def test_runtime_trace_exit_stderr_and_warning_filtering(tmp_path: Path) -> None:
    runner = Runner()
    runner.normalizer_returncode = 7
    runner.normalizer_stderr = (
        b"trace: enter formula\nwarning: runtime fallback\nTotal warnings: 0\n" + NORMALIZED_STATS
    )
    report = MpSiemSdk(runner=runner).validate("formula", [case()], make_config(tmp_path))
    observed = report.cases[0]
    assert observed.error == "mp_sdk_process_failed:returncode"
    assert observed.error.split(":")[0] == "mp_sdk_process_failed"
    assert observed.exit_code == 7
    assert "trace: enter formula" in observed.stderr
    assert "trace: normalization path" in observed.trace
    assert "trace: enter formula" in observed.diagnostics
    assert "trace: normalization path" in observed.diagnostics
    assert observed.trace_exit_code == 0
    assert observed.warnings == ["warning: runtime fallback"]
    assert report.warnings == ["warning: macro is deprecated", "warning: runtime fallback"]
    assert "Total warnings: 0" not in report.warnings
    assert "--trace" not in runner.commands[1]
    assert "--trace" in runner.commands[2]


def test_mismatch_has_structural_field_diffs(tmp_path: Path) -> None:
    runner = Runner(events={"raw": {
        "nested": {"value": 2, "actual_only": True},
        "items": [1, 3],
        "kind": "1",
    }})
    expected = {
        "nested": {"value": 1, "expected_only": None},
        "items": [1],
        "kind": 1,
    }
    report = MpSiemSdk(runner=runner).validate(
        "formula",
        [case(expected_event=expected)],
        make_config(tmp_path),
    )
    result = report.cases[0]
    assert result.error == "mp_sdk_event_mismatch"
    diffs = {(item.path, item.change): item for item in result.field_diffs}
    assert diffs[("/nested/value", "value_mismatch")].expected == 1
    assert diffs[("/nested/value", "value_mismatch")].actual == 2
    assert ("/nested/expected_only", "missing") in diffs
    assert ("/nested/actual_only", "unexpected") in diffs
    assert ("/items/1", "unexpected") in diffs
    assert ("/kind", "type_mismatch") in diffs


def test_unexpected_normalization_includes_actual_event(tmp_path: Path) -> None:
    runner = Runner(events={"raw": {"uuid": "automatic", "value": "surprise"}})
    report = MpSiemSdk(runner=runner).validate(
        "formula",
        [case(expect="rejected")],
        make_config(tmp_path),
    )
    result = report.cases[0]
    assert result.error == "mp_sdk_expected_rejection"
    assert result.status == "normalized"
    assert result.actual_event == {"value": "surprise"}
    assert result.exit_code == 0


def test_expected_normalization_cannot_be_replaced_by_rejection(tmp_path: Path) -> None:
    runner = Runner(rejected={"raw"})
    report = MpSiemSdk(runner=runner).validate(
        "formula",
        [case(expect="normalized")],
        make_config(tmp_path),
    )
    result = report.cases[0]
    assert result.error == "mp_sdk_expected_normalized"
    assert result.status == "rejected"
    assert result.ok is False and report.replay_ok is False


def test_compare_rejects_observation_from_another_raw(tmp_path: Path) -> None:
    sdk = MpSiemSdk(runner=Runner())
    config = make_config(tmp_path)
    compiled = sdk.compile_formula("formula", config)
    assert compiled.artifact is not None
    replayed = sdk.replay(compiled.artifact, [case()], config)
    observed = replayed.cases[0].model_copy(update={
        "raw_sha256": hashlib.sha256(b"other raw").hexdigest(),
    })
    compared = sdk.compare(replayed.model_copy(update={"cases": [observed]}), [case()])
    assert compared.ok is False
    assert compared.cases[0].error == "mp_sdk_config_invalid:replay_raw_mismatch"


def test_split_compile_replay_compare_and_expectation_only_cache(tmp_path: Path) -> None:
    runner = Runner()
    sdk = MpSiemSdk(runner=runner)
    config = make_config(tmp_path)
    compiled = sdk.compile_formula("formula", config)
    assert compiled.ok and compiled.artifact is not None
    assert compiled.artifact.graph_bytes == b'{"graph":true}'
    assert compiled.artifact.config_fingerprint
    assert compiled.artifact.environment_fingerprint
    with pytest.raises(ValidationError):
        compiled.artifact.graph_sha256 = "changed"

    replayed = sdk.replay(compiled.artifact, [case()], config)
    assert replayed.ok
    assert replayed.cases[0].actual_event == {"value": "actual"}
    compared = sdk.compare(replayed, [case(expected_event={"value": "wrong"})])
    assert compared.cases[0].error == "mp_sdk_event_mismatch"
    changed = sdk.compare(replayed, [case(expected_event={"value": "actual"})])
    assert changed.ok
    assert runner.rcc_calls == runner.replay_calls == 1

    first = sdk.validate("formula", [case(expected_event={"value": "wrong"})], config)
    second = sdk.validate("formula", [case(expected_event={"value": "actual"})], config)
    assert not first.ok and second.ok
    assert second.cache_hits == ["compile", "replay"]
    assert runner.rcc_calls == runner.replay_calls == 1
    assert {"config", "compile", "replay", "compare", "total"} <= second.timings_ms.keys()


def test_cache_keys_include_config_and_environment(tmp_path: Path, monkeypatch) -> None:
    runner = Runner()
    sdk = MpSiemSdk(runner=runner)
    config = make_config(tmp_path)
    first = sdk.validate("formula", [case()], config)
    config.taxonomy.write_text('{"time":{"auto":false},"uuid":{"auto":false}}', encoding="utf-8")
    changed_config = sdk.validate("formula", [case()], config)
    assert changed_config.config_fingerprint != first.config_fingerprint
    assert runner.rcc_calls == 2
    monkeypatch.setenv("LANG", "mp-sdk-test-locale")
    changed_environment = sdk.validate("formula", [case()], config)
    assert changed_environment.environment_fingerprint != first.environment_fingerprint
    assert runner.rcc_calls == 3


def test_nested_knowledge_base_content_changes_invalidate_replay_cache(tmp_path: Path) -> None:
    nested = tmp_path / "nested" / "rules.txt"
    nested.parent.mkdir()
    nested.write_bytes(b"one")
    runner = Runner()
    sdk = MpSiemSdk(runner=runner)
    config = make_config(tmp_path)
    first = sdk.validate("formula", [case()], config)
    before = nested.stat()

    # Preserve size and mtime: only a content hash can detect this edit.
    nested.write_bytes(b"two")
    os.utime(nested, ns=(before.st_atime_ns, before.st_mtime_ns))
    second = sdk.validate("formula", [case()], config)
    assert second.config_fingerprint != first.config_fingerprint
    assert runner.rcc_calls == 2


def test_cache_is_lru_bounded_and_results_are_defensive_copies(tmp_path: Path) -> None:
    runner = Runner()
    sdk = MpSiemSdk(runner=runner, cache_entries=1)
    config = make_config(tmp_path)
    one = sdk.compile_formula("one", config)
    one.warnings.append("caller mutation")
    sdk.compile_formula("two", config)
    sdk.compile_formula("one", config)
    assert runner.rcc_calls == 3
    repeated = sdk.compile_formula("one", config)
    assert repeated.cache_hit
    assert "caller mutation" not in repeated.warnings


def test_cache_byte_budget_can_disable_retention(tmp_path: Path) -> None:
    runner = Runner()
    sdk = MpSiemSdk(runner=runner, cache_bytes=1)
    config = make_config(tmp_path)
    assert not sdk.compile_formula("formula", config).cache_hit
    assert not sdk.compile_formula("formula", config).cache_hit
    assert runner.rcc_calls == 2


def test_artifact_integrity_and_config_compatibility_are_checked(tmp_path: Path) -> None:
    runner = Runner()
    sdk = MpSiemSdk(runner=runner)
    config = make_config(tmp_path)
    compiled = sdk.compile_formula("formula", config)
    artifact = compiled.artifact
    assert artifact is not None
    invalid = MpGraphArtifact(
        graph_bytes=b"not-the-declared-graph",
        graph_sha256=artifact.graph_sha256,
        formula_sha256=artifact.formula_sha256,
        config_fingerprint=artifact.config_fingerprint,
        environment_fingerprint=artifact.environment_fingerprint,
        automatic_fields=artifact.automatic_fields,
    )
    rejected = sdk.replay(invalid, [case()], config)
    assert rejected.errors == ["mp_sdk_config_invalid:artifact_graph_hash"]
    assert runner.replay_calls == 0


def test_filesystem_and_invalid_taxonomy_errors_do_not_escape(tmp_path: Path, monkeypatch) -> None:
    runner = Runner()
    sdk = MpSiemSdk(runner=runner)
    config = make_config(tmp_path)
    config.taxonomy.write_text("not-json", encoding="utf-8")
    invalid = sdk.validate("formula", [case()], config)
    assert invalid.errors[0].startswith("mp_sdk_config_invalid:taxonomy_json:")

    config.taxonomy.write_text("{}", encoding="utf-8")
    original_open = Path.open

    def denied(self, *args, **kwargs):
        if self == config.taxonomy:
            raise PermissionError("denied")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", denied)
    failed = sdk.validate("formula", [case()], config)
    assert failed.errors == ["mp_sdk_filesystem_failed:config:PermissionError"]
    assert failed.errors[0].split(":")[0] == "mp_sdk_filesystem_failed"


def test_graph_and_normalized_output_size_limits(tmp_path: Path) -> None:
    class LargeGraphRunner(Runner):
        def __call__(self, command, **kwargs):
            if command[0].endswith("rcc"):
                self.commands.append(command)
                output = next(Path(item.split("=", 1)[1]) for item in command if item.startswith("--output="))
                output.write_bytes(b"12345")
                return subprocess.CompletedProcess(command, 0, stdout=b"", stderr=b"")
            return super().__call__(command, **kwargs)

    graph = MpSiemSdk(runner=LargeGraphRunner()).validate(
        "formula", [case()], make_config(tmp_path, max_graph_bytes=4)
    )
    assert graph.errors == ["mp_sdk_invalid_output:file_too_large:formulas_graph.json"]
    assert graph.errors[0].split(":")[0] == "mp_sdk_invalid_output"

    runner = Runner()
    output = MpSiemSdk(runner=runner).validate("formula", [case()], make_config(tmp_path, max_output_bytes=4))
    assert output.cases[0].error.startswith("mp_sdk_invalid_output:file_too_large:normalized.json")


def test_config_from_env_rejects_invalid_numeric_limits(monkeypatch) -> None:
    monkeypatch.setenv("MP_SIEM_SDK_NORMALIZER_CLI", "normalizer")
    monkeypatch.setenv("MP_SIEM_SDK_RCC", "rcc")
    monkeypatch.setenv("MP_SIEM_SDK_TAXONOMY", "taxonomy")
    monkeypatch.setenv("MP_SIEM_SDK_KB", "kb")
    monkeypatch.setenv("MP_SIEM_SDK_TIMEOUT_SECONDS", "forever")
    with pytest.raises(ValueError, match="mp_sdk_config_invalid:MP_SIEM_SDK_TIMEOUT_SECONDS"):
        config_from_env()
    monkeypatch.setenv("MP_SIEM_SDK_TIMEOUT_SECONDS", "30")
    monkeypatch.setenv("MP_SIEM_SDK_OVERALL_TIMEOUT_SECONDS", "inf")
    with pytest.raises(ValueError, match="mp_sdk_config_invalid:environment"):
        config_from_env()
