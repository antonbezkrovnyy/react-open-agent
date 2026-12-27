import json
import subprocess
from pathlib import Path

import pytest

from mp_siem_sdk import MpEvidenceCase, MpSiemSdk, MpSiemSdkConfig
from mp_siem_sdk.services.config import config_from_env


class FakeRunner:
    def __init__(self, expected_by_raw=None, rejected=None, rcc_returncode=0):
        self.expected_by_raw = expected_by_raw or {}
        self.rejected = rejected or set()
        self.rcc_returncode = rcc_returncode
        self.commands = []
        self.kwargs = []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        self.kwargs.append(kwargs)
        if command[0].endswith("rcc"):
            output = next(Path(item.split("=", 1)[1]) for item in command if item.startswith("--output="))
            output.write_text('{"graph":true}', encoding="utf-8")
            if self.rcc_returncode:
                return subprocess.CompletedProcess(
                    command,
                    self.rcc_returncode,
                    stdout=b"",
                    stderr=b"formula.xp:3:1: used enum 'subject' value 'network' is not allowed\n",
                )
            return subprocess.CompletedProcess(command, self.rcc_returncode, stdout=b"Build success\nTotal warnings: 0\nTotal errors: 0\n")
        if "--trace" in command:
            raws = kwargs["stdin"].read().decode("utf-8").splitlines()
            if len(raws) > 1:
                trace = "".join(f"---#{index}---\nSUCCESS\n" for index in range(1, len(raws) + 1))
                return subprocess.CompletedProcess(command, 0, stdout=trace.encode(), stderr=b"")
            return subprocess.CompletedProcess(command, 0, stdout=b"trace: formula path\n", stderr=b"")
        raws = kwargs["stdin"].read().decode("utf-8").splitlines()
        not_normalized = next(Path(item.split("=", 1)[1]) for item in command if item.startswith("--not-norm="))
        if len(raws) == 1:
            raw = raws[0]
            if raw in self.rejected:
                not_normalized.write_text('{"raw":"rejected"}', encoding="utf-8")
                return subprocess.CompletedProcess(command, 0, stderr=b"Normalized: 0 (0.00%)\nNot normalized: 1 (100.00%)\nTotal: 1\n")
            event = self.expected_by_raw[raw]
            kwargs["stdout"].write(json.dumps(event).encode("utf-8"))
            return subprocess.CompletedProcess(command, 0, stderr=b"Normalized: 1 (100.00%)\nNot normalized: 0 (0.00%)\nTotal: 1\n")
        rejected_count = 0
        for raw in raws:
            if raw in self.rejected:
                rejected_count += 1
                with not_normalized.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({"body": raw}) + "\n")
                continue
            kwargs["stdout"].write(json.dumps({**self.expected_by_raw[raw], "body": raw}).encode() + b"\n")
        normalized_count = len(raws) - rejected_count
        stats = (
            f"Normalized: {normalized_count} (0.00%)\n"
            f"Not normalized: {rejected_count} (0.00%)\nTotal: {len(raws)}\n"
        ).encode()
        return subprocess.CompletedProcess(command, 0, stderr=stats)


def config(tmp_path: Path) -> MpSiemSdkConfig:
    normalizer = tmp_path / "normalizer-cli"
    rcc = tmp_path / "rcc"
    normalizer.write_bytes(b"")
    rcc.write_bytes(b"")
    taxonomy = tmp_path / "taxonomy.json"
    taxonomy.write_text('{"time":{"auto":false},"uuid":{"auto":true},"body":{"auto":true}}', encoding="utf-8")
    return MpSiemSdkConfig(normalizer_cli=normalizer, rcc=rcc, taxonomy=taxonomy, knowledge_base=tmp_path)


def test_graph_and_replay_match_expected_nonautomatic_event(tmp_path: Path) -> None:
    expected = {"time": "2026-01-01T00:00:00Z", "msgid": "603"}
    runner = FakeRunner(expected_by_raw={"raw-one": {**expected, "uuid": "automatic"}}, rejected={"raw-two"})
    evidence = [
        MpEvidenceCase(case_id="positive", raw="raw-one", expected_event=expected),
        MpEvidenceCase(case_id="negative", raw="raw-two", expect="rejected"),
    ]
    report = MpSiemSdk(runner=runner).validate("TEXT = 'raw'", evidence, config(tmp_path))
    assert report.ok and report.graph_ok and report.replay_ok
    assert report.external_acceptance == "not_run"
    assert report.cases[0].actual_event == expected
    assert report.cases[1].status == "rejected"


def test_exact_mismatch_is_not_hidden(tmp_path: Path) -> None:
    runner = FakeRunner(expected_by_raw={"raw-one": {"time": "wrong"}})
    evidence = [MpEvidenceCase(case_id="positive", raw="raw-one", expected_event={"time": "expected"})]
    report = MpSiemSdk(runner=runner).validate("TEXT = 'raw'", evidence, config(tmp_path))
    assert not report.ok
    assert report.graph_ok and not report.replay_ok
    assert report.cases[0].error == "mp_sdk_event_mismatch"
    assert report.cases[0].actual_event == {"time": "wrong"}


def test_rcc_failure_stops_before_replay(tmp_path: Path) -> None:
    runner = FakeRunner(rcc_returncode=2)
    evidence = [MpEvidenceCase(case_id="positive", raw="raw-one")]
    report = MpSiemSdk(runner=runner).validate("TEXT = 'bad'", evidence, config(tmp_path))
    assert not report.ok and not report.graph_ok and not report.replay_ok
    assert report.errors == ["mp_sdk_rcc_failed:2"]
    assert report.errors[0].split(":")[0] == "mp_sdk_rcc_failed"
    assert report.diagnostics == ["formula.xp:3:1: used enum 'subject' value 'network' is not allowed"]
    assert runner.kwargs[0]["stdout"] is subprocess.PIPE
    assert runner.kwargs[0]["stderr"] is subprocess.PIPE
    assert report.cases == []


def test_empty_evidence_is_a_config_error(tmp_path: Path) -> None:
    report = MpSiemSdk(runner=FakeRunner()).validate("TEXT = 'raw'", [], config(tmp_path))
    assert not report.ok
    assert report.errors == ["mp_sdk_config_invalid:evidence_empty"]
    assert report.errors[0].split(":")[0] == "mp_sdk_config_invalid"


def test_config_from_env_requires_controller_owned_paths(monkeypatch):
    for name in ("MP_SIEM_SDK_NORMALIZER_CLI", "MP_SIEM_SDK_RCC", "MP_SIEM_SDK_TAXONOMY", "MP_SIEM_SDK_KB"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValueError, match="missing_env:MP_SIEM_SDK_NORMALIZER_CLI"):
        config_from_env()
