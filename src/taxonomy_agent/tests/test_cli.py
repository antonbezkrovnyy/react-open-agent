import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from taxonomy_agent.entrypoints import cli


def normalization():
    return {
        "ok": True,
        "parser_id": "rubackup.603.pool_group_deleted",
        "raw": "raw",
        "context": {},
        "captures": {},
        "normalized": {"event_message_id": "603"},
        "lineage": [],
        "unused_captures": {},
        "errors": [],
        "parser_trace": [],
    }


def test_cli_defaults_to_native_and_selects_mp_explicitly(monkeypatch, capsys):
    calls = []

    class Native:
        def status(self):
            return {"ok": True, "mode": "native"}

    class Mp:
        def __init__(self, taxonomy):
            calls.append(taxonomy)

        def status(self):
            return {"ok": True, "mode": "mp"}

    monkeypatch.setattr(cli, "RuntimeNativeTaxonomy", Native)
    monkeypatch.setattr(cli, "RuntimeMpTaxonomy", Mp)

    assert cli.main(["status"]) == 0
    native = json.loads(capsys.readouterr().out)
    assert cli.main(["--mode", "mp", "--taxonomy", "mp_siem_28.0", "status"]) == 0
    mp = json.loads(capsys.readouterr().out)

    assert native["mode"] == "native"
    assert mp["mode"] == "mp"
    assert calls == ["mp_siem_28.0"]


@pytest.mark.mp
def test_mp_cli_requires_reference_before_runtime(monkeypatch, capsys):
    def unexpected(*args, **kwargs):
        raise AssertionError("MP runtime must not be constructed without an explicit reference")

    monkeypatch.setattr(cli, "RuntimeMpTaxonomy", unexpected)
    assert cli.main(["--mode", "mp", "status"]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "taxonomy_reference_required"


@pytest.mark.native
def test_native_cli_requires_record_metadata_before_runtime_or_case(monkeypatch, capsys):
    def unexpected():
        raise AssertionError("runtime must not be constructed")

    monkeypatch.setattr(cli, "RuntimeNativeTaxonomy", unexpected)
    code = cli.main(["map", "--parser-id", "rubackup.603.pool_group_deleted", "--raw", "raw"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 1
    assert payload["error"] == "factory_record_metadata_required"
    assert set(payload["fields"]) == {"record_id", "tenant_id", "received_timestamp", "raw_reference"}


@pytest.mark.native
def test_native_cli_normalizes_and_calls_native_authoring_with_exact_metadata(monkeypatch, capsys):
    captured = {}
    record_id = uuid4()

    class Upstream:
        parser_snapshot = SimpleNamespace(version=2)
        snapshot = SimpleNamespace(version=3)

        def normalize(self, parser_id, raw, context):
            captured["normalize"] = (parser_id, raw, context)
            return normalization()

    class Native:
        normalization_service = Upstream()

    class Authoring:
        def __init__(self, runtime):
            captured["runtime"] = runtime

        def research_normalized(self, normalized, **kwargs):
            captured["normalized"] = normalized
            captured.update(kwargs)
            return {"ok": True, "decision": "new_mapping"}

    monkeypatch.setattr(cli, "RuntimeNativeTaxonomy", Native)
    monkeypatch.setattr(cli, "AuthoringNativeTaxonomy", Authoring)
    code = cli.main(
        [
            "map",
            "--parser-id",
            "rubackup.603.pool_group_deleted",
            "--raw",
            "raw",
            "--context",
            '{"timezone":"UTC"}',
            "--record-id",
            str(record_id),
            "--tenant-id",
            "tenant-a",
            "--received-timestamp",
            "2026-12-23T00:00:00Z",
            "--raw-reference",
            "archive/record-1",
            "--save",
        ]
    )
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["ok"] is True
    assert captured["normalize"] == ("rubackup.603.pool_group_deleted", "raw", {"timezone": "UTC"})
    assert captured["normalized"].parser_id == "rubackup.603.pool_group_deleted"
    assert captured["record_id"] == record_id
    assert captured["tenant_id"] == "tenant-a"
    assert captured["received_timestamp"].isoformat() == "2026-12-23T00:00:00+00:00"
    assert captured["raw_reference"] == "archive/record-1"
    assert captured["parser_release"] == 2
    assert captured["normalization_release"] == 3
    assert captured["allow_save"] is True
    assert captured["allow_publish"] is False


@pytest.mark.mp
@pytest.mark.reference_mp_siem_8_0
def test_mp_cli_preserves_mp_authoring_options(monkeypatch, capsys):
    captured = {}

    class Mp:
        def __init__(self, taxonomy):
            captured["taxonomy"] = taxonomy

    class Authoring:
        def __init__(self, runtime):
            captured["runtime"] = runtime

        def research(self, parser_id, raw, task, **kwargs):
            captured.update({"parser_id": parser_id, "raw": raw, "task": task, **kwargs})
            return {"ok": True}

    monkeypatch.setattr(cli, "RuntimeMpTaxonomy", Mp)
    monkeypatch.setattr(cli, "AuthoringMpTaxonomy", Authoring)
    code = cli.main(
        [
            "--mode",
            "mp",
            "--taxonomy",
            "mp_siem_8.0",
            "map",
            "--parser-id",
            "rubackup.603.pool_group_deleted",
            "--raw",
            "raw",
            "--target-mode",
            "mp",
            "--case-less",
            "--mp-formula",
            "TEXT = '603'",
        ]
    )
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["ok"] is True
    assert captured["taxonomy"] == "mp_siem_8.0"
    assert captured["target_mode"] == "mp"
    assert captured["mp_formula"] == "TEXT = '603'"
    assert captured["create_case"] is False
    assert captured["allow_save"] is False


@pytest.mark.mp
@pytest.mark.reference_mp_siem_8_0
def test_cli_runtime_and_search_mode_options_do_not_collide(monkeypatch, capsys):
    captured = {}

    class Mp:
        def __init__(self, taxonomy):
            pass

        def search_taxonomy(self, query, kind, mode, limit):
            captured.update({"query": query, "kind": kind, "mode": mode, "limit": limit})
            return {"ok": True}

    monkeypatch.setattr(cli, "RuntimeMpTaxonomy", Mp)
    code = cli.main(["--mode", "mp", "--taxonomy", "mp_siem_8.0", "search", "event", "--mode", "exact"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["ok"] is True
    assert captured == {"query": "event", "kind": "", "mode": "exact", "limit": 12}
