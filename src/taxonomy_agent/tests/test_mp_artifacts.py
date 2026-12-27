import hashlib
import io
import json
from types import SimpleNamespace
import zipfile

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from mp_siem_sdk import MpCompileReport, MpGraphArtifact, MpValidationReport
import pytest

from taxonomy_agent.agent.loop import run_suggest
from taxonomy_agent.config import ApiSettings
from taxonomy_agent.domain.models.mapping import MappingResult
from taxonomy_agent.domain.models.mp_artifact import MpXpArtifact


from taxonomy_agent.entrypoints.api import create_app
from taxonomy_agent.services import publication
from taxonomy_agent.services.mp_artifacts import (
    _canonical_expected_event,
    artifact_package,
    get_mp_artifact,
    list_latest_mp_formulas,
    list_mp_artifacts,
    prepare_mp_artifact,
    store_unchanged_mp_artifact,
)

from conftest import expected_cisco_event


pytestmark = pytest.mark.mp
FORMULA = b"TEXT = '<{$message=STRING}>'\n"
GRAPH = b'{"formulas_graph": "official"}\n'
RUNTIME_RUN_ID = "a" * 32


def make_artifact(observation) -> MpXpArtifact:
    formula_sha256 = hashlib.sha256(FORMULA).hexdigest()
    graph_sha256 = hashlib.sha256(GRAPH).hexdigest()
    return MpXpArtifact(
        case_id="case-1",
        research_id=1,
        runtime_run_id=RUNTIME_RUN_ID,
        parser_id=observation.parser.parser_id,
        parser_release=observation.parser.parser_release,
        normalization_release=observation.parser.normalization_release,
        taxonomy_release=0,
        taxonomy="mp_siem_8.0",
        formula=FORMULA,
        graph=GRAPH,
        validation=MpValidationReport(
            ok=True,
            graph_ok=True,
            replay_ok=True,
            formula_sha256=formula_sha256,
            graph_sha256=graph_sha256,
        ).model_dump(mode="json"),
    )


def test_artifact_identity_requires_nonempty_official_content(observation):
    artifact = make_artifact(observation)
    with pytest.raises(ValueError, match="taxonomy_mp_artifact_content_required"):
        artifact.model_copy(update={"formula": b""}).identified(taxonomy_release=1, created_at="now")
    with pytest.raises(ValueError, match="taxonomy_mp_artifact_mismatch"):
        artifact.model_copy(update={"graph": b"changed"}).identified(taxonomy_release=1, created_at="now")


def test_prepare_artifact_uses_independent_official_report(observation, monkeypatch):
    formula_sha256 = hashlib.sha256(FORMULA).hexdigest()
    graph_sha256 = hashlib.sha256(GRAPH).hexdigest()

    class Sdk:
        evidence = []

        def validate(self, formula, evidence, config):
            self.evidence = list(evidence)
            return MpValidationReport(
                ok=True,
                graph_ok=True,
                replay_ok=True,
                formula_sha256=formula_sha256,
                graph_sha256=graph_sha256,
            )

        def compile_formula(self, formula, config):
            return MpCompileReport(
                ok=True,
                artifact=MpGraphArtifact(
                    graph_bytes=GRAPH,
                    graph_sha256=graph_sha256,
                    formula_sha256=formula_sha256,
                    config_fingerprint="config",
                    environment_fingerprint="environment",
                ),
                formula_sha256=formula_sha256,
                graph_sha256=graph_sha256,
            )

    sdk = Sdk()
    monkeypatch.setattr("taxonomy_agent.services.mp_artifacts.get_mp_siem_sdk", lambda: sdk)
    monkeypatch.setattr("taxonomy_agent.services.mp_artifacts.config_from_env", lambda: object())
    result = prepare_mp_artifact(
        observation,
        negative_evidence=["negative raw"],
        case_id="case-1",
        research_id=1,
        runtime_run_id=RUNTIME_RUN_ID,
        taxonomy="mp_siem_8.0",
        formula=FORMULA.decode(),
        expected_event=expected_cisco_event(),
    )
    assert result["ok"] is True
    assert result["artifact"].formula == FORMULA
    assert result["artifact"].graph == GRAPH
    assert [case.expect for case in sdk.evidence] == ["normalized", "rejected"]
    assert sdk.evidence[0].expected_event["time"] == "2023-02-12T10:00:30.000Z"
    assert {
        key: value
        for key, value in sdk.evidence[0].expected_event.items()
        if key != "time"
    } == {key: value for key, value in expected_cisco_event().items() if key != "time"}


def test_expected_mp_datetimes_use_official_utc_milliseconds():
    event = _canonical_expected_event("mp_siem_8.0", {
        "time": "2023-02-12T13:00:30.123456+03:00",
        "original_time": "2023-02-12T10:00:30Z",
        "msgid": "106100",
    })
    assert event == {
        "time": "2023-02-12T10:00:30.123Z",
        "original_time": "2023-02-12T10:00:30.000Z",
        "msgid": "106100",
    }


def test_canonical_expected_event_merges_exact_parser_owned_outputs():
    event = _canonical_expected_event(
        "mp_siem_28.0",
        {
            "id": "mp_siem_cisco_firepower_ips_syslog_ips",
            "time": "1970-02-23T12:47:35Z",
            "action": "deny",
        },
        parser_observation={
            "msgid": "cisco.firepower.ips",
            "time": "1970-02-23T12:47:35.000Z",
        },
    )
    assert event == {
        "id": "mp_siem_cisco_firepower_ips_syslog_ips",
        "time": "1970-02-23T12:47:35.000Z",
        "action": "deny",
        "msgid": "cisco.firepower.ips",
    }
    with pytest.raises(ValueError, match="taxonomy_mp_parser_owned_output_conflict:msgid"):
        _canonical_expected_event(
            "mp_siem_28.0",
            {"msgid": "other.message", "time": "1970-02-23T12:47:35Z"},
            parser_observation={
                "msgid": "cisco.firepower.ips",
                "time": "1970-02-23T12:47:35.000Z",
            },
        )


def test_prepare_artifact_rejects_conflicting_parser_owned_mapping_output(observation, monkeypatch):
    called = False

    class Sdk:
        def validate(self, formula, evidence, config):
            nonlocal called
            called = True
            raise AssertionError("conflicting expected event must fail before SDK replay")

    monkeypatch.setattr("taxonomy_agent.services.mp_artifacts.get_mp_siem_sdk", lambda: Sdk())
    result = prepare_mp_artifact(
        observation,
        negative_evidence=[],
        case_id="case-1",
        research_id=1,
        runtime_run_id=RUNTIME_RUN_ID,
        taxonomy="mp_siem_28.0",
        formula=FORMULA.decode(),
        expected_event={"msgid": "different", "time": "2023-02-12T10:00:30Z"},
        parser_observation={"msgid": "cisco.asa.106100", "time": "2023-02-12T10:00:30.000Z"},
    )
    assert result["ok"] is False
    assert result["error"] == "taxonomy_mp_validation_failed"
    assert result["errors"] == ["taxonomy_mp_parser_owned_output_conflict:msgid"]
    assert called is False


def test_failed_official_validation_creates_no_artifact(observation, monkeypatch):
    monkeypatch.setattr("taxonomy_agent.services.mp_artifacts.config_from_env", lambda: object())

    class Sdk:
        def validate(self, formula, evidence, config):
            return MpValidationReport(ok=False, graph_ok=False, replay_ok=False)

    monkeypatch.setattr("taxonomy_agent.services.mp_artifacts.get_mp_siem_sdk", lambda: Sdk())
    result = prepare_mp_artifact(
        observation,
        negative_evidence=[],
        case_id="case-1",
        research_id=1,
        runtime_run_id=None,
        taxonomy="mp_siem_8.0",
        formula=FORMULA.decode(),
        expected_event=expected_cisco_event(),
    )
    assert result["ok"] is False
    assert result["error"] == "taxonomy_mp_validation_failed"
    assert "artifact" not in result


def test_mp_controller_publishes_only_with_durable_artifact(
    taxonomy_service,
    observation,
    definition,
    monkeypatch,
):
    monkeypatch.setattr(taxonomy_service, "inspect_normalization", lambda *args: {
        "ok": True,
        "errors": [],
        "observation": observation.model_dump(mode="json"),
        "normalization": {
            "normalized": {field.name: field.value for field in observation.normalized},
            "lineage": [field.lineage.model_dump(mode="json") for field in observation.normalized],
        },
        "field_metadata": [],
    })
    captured = {}

    def prepared(observed, **kwargs):
        captured.update(kwargs)
        return {
            "ok": True,
            "artifact": make_artifact(observed).model_copy(update={"case_id": kwargs["case_id"]}),
            "validation": make_artifact(observed).validation,
        }

    monkeypatch.setattr("taxonomy_agent.agent.loop.prepare_mp_artifact", prepared)
    tools_by_name = {}

    class FakeAgent:
        def invoke(self, payload, config=None):
            tools = {tool.name: tool for tool in tools_by_name["tools"]}
            assert tools["upsert_mapping"].invoke({"mapping": definition.model_dump(mode="json")})["ok"]
            assert tools["preview_mapping"].invoke({})["ok"] is True
            validation = tools["validate_draft"].invoke({"detail": "full"})
            assert validation["ok"] is True
            assert tools["set_case"].invoke({
                "case_id": captured["case_id"],
                "reason": "Exact mapping and official XP evidence pass.",
                "mp_formula": FORMULA.decode(),
            })["ok"] is True
            assert tools["submit"].invoke({"case_id": captured["case_id"]})["ok"] is True
            return {"messages": [AIMessage(content=json.dumps({
                "decision": "new_mapping",
                "parser_id": observation.parser.parser_id,
                "reason": "Exact mapping and official XP evidence pass.",
                "state_hash": validation["state_hash"],
                "limitations": [],
                "unused_normalized_reasons": {},
            }))]}

    def create(model, tools, system_prompt, middleware=None, **kwargs):
        tools_by_name["tools"] = tools
        return FakeAgent()

    original_start_case = taxonomy_service.start_case

    def start_case(*args, **kwargs):
        case = original_start_case(*args, **kwargs)
        captured["case_id"] = case["case_id"]
        return case

    monkeypatch.setattr(taxonomy_service, "start_case", start_case)
    result = run_suggest(
        taxonomy_service,
        observation.parser.parser_id,
        observation.raw_evidence,
        create_case=True,
        allow_save=True,
        allow_publish=True,
        target_mode="mp",
        runtime_run_id=RUNTIME_RUN_ID,
        agent_factory=create,
        model_factory=lambda: object(),
    )
    assert result["ok"] is True, result
    assert captured["runtime_run_id"] == RUNTIME_RUN_ID
    assert captured["formula"] == FORMULA.decode()
    metadata = result["mp_artifact"]
    assert metadata["case_id"] == captured["case_id"]
    assert metadata["taxonomy_release"] == 1
    stored = get_mp_artifact(metadata["artifact_id"])
    assert stored is not None and stored.formula == FORMULA and stored.graph == GRAPH


def test_publication_stores_exact_artifact_idempotently(taxonomy_service, candidate, observation):
    artifact = make_artifact(observation)
    saved = taxonomy_service.save_draft(candidate, normalization_release=1)
    published = taxonomy_service.publish_draft(saved["draft_id"], mp_artifact=artifact)
    assert published["ok"] is True
    metadata = published["mp_artifact"]
    assert metadata["taxonomy_release"] == 1
    assert "formula" not in metadata and "graph" not in metadata

    stored = get_mp_artifact(metadata["artifact_id"])
    assert stored is not None
    assert stored.formula == FORMULA
    assert stored.graph == GRAPH
    assert stored.public_dict() == metadata
    assert taxonomy_service.publish_draft(saved["draft_id"], mp_artifact=artifact)["mp_artifact"] == metadata
    assert list_mp_artifacts(runtime_run_id=RUNTIME_RUN_ID) == [metadata]


def test_unchanged_mapping_reuses_active_artifact(taxonomy_service, candidate, observation):
    artifact = make_artifact(observation)
    saved = taxonomy_service.save_draft(candidate, normalization_release=1)
    published = taxonomy_service.publish_draft(saved["draft_id"], mp_artifact=artifact)
    assert published["ok"] is True
    active_artifact = published["mp_artifact"]
    conflicting = make_artifact(observation).model_copy(update={"case_id": "another-case"})
    reused = taxonomy_service.publish_draft(saved["draft_id"], mp_artifact=conflicting)
    assert reused["ok"] is True, reused
    assert reused["mp_artifact"] == active_artifact


def test_rebind_keeps_unchanged_parser_artifact_authoritative(taxonomy, definition, observation):
    from taxonomy_agent.storage.db import session_scope
    from taxonomy_agent.services.mp_artifacts import get_mp_artifact_for_release

    original = store_unchanged_mp_artifact(make_artifact(observation), taxonomy_release=1)
    changed_artifact = store_unchanged_mp_artifact(
        make_artifact(observation).model_copy(update={"parser_id": "aaa.changed", "case_id": "case-changed"}),
        taxonomy_release=1,
    )
    owned_artifact = store_unchanged_mp_artifact(
        make_artifact(observation).model_copy(update={"parser_id": "aaa.owned", "case_id": "case-owned"}),
        taxonomy_release=2,
    )
    other = definition.model_copy(update={"parser_id": "aaa.other"})
    changed_old = definition.model_copy(update={"parser_id": "aaa.changed"})
    changed_new = changed_old.model_copy(update={"unused_normalized_reasons": {"event_message": "changed semantics"}})
    owned_old = definition.model_copy(update={"parser_id": "aaa.owned"})
    previous = taxonomy.model_copy(
        update={"version": 1, "mappings": [definition, changed_old, owned_old], "content_hash": ""}
    ).identified()
    published = taxonomy.model_copy(
        update={"version": 2, "mappings": [definition, other, changed_new, owned_old], "content_hash": ""}
    ).identified()
    with session_scope() as session:
        publication._rebind_unchanged_parser_artifacts(session, previous, published, version=2)
    rebound = get_mp_artifact_for_release(definition.parser_id, 2)
    assert rebound is not None
    assert rebound.formula_sha256 == original["formula_sha256"]
    assert get_mp_artifact_for_release(definition.parser_id, 1).artifact_id == original["artifact_id"]
    assert get_mp_artifact_for_release("aaa.other", 2) is None
    assert get_mp_artifact_for_release("aaa.changed", 2) is None
    assert get_mp_artifact_for_release("aaa.changed", 1).artifact_id == changed_artifact["artifact_id"]
    assert get_mp_artifact_for_release("aaa.owned", 2).artifact_id == owned_artifact["artifact_id"]


def test_artifact_failure_rolls_back_mapping_release(taxonomy_service, candidate, observation, monkeypatch):
    artifact = make_artifact(observation)
    saved = taxonomy_service.save_draft(candidate, normalization_release=1)
    monkeypatch.setattr(publication, "index_snapshot", lambda *args, **kwargs: {"ok": False})
    result = taxonomy_service.publish_draft(saved["draft_id"], mp_artifact=artifact)
    assert result["ok"] is False
    assert taxonomy_service.load_active().version == 0
    artifact_id = artifact.identified(taxonomy_release=1, created_at="probe").artifact_id
    assert get_mp_artifact(artifact_id) is None


def test_mp_map_requires_artifact_for_active_mapping(taxonomy_service, observation, normalization_result):
    class Service:
        taxonomy = "mp_siem_8.0"

        def status(self):
            return {"ok": True}

        def load_active(self):
            return SimpleNamespace(version=1)

        def map_normalized(self, normalization, *, parser_release, normalization_release):
            return MappingResult(ok=True, event={"msgid": "106100"}, lineage=[], errors=[], unmapped_normalized=[])

    request = {
        "normalization": normalization_result.model_dump(mode="json"),
        "parser_release": 1,
        "normalization_release": 1,
    }
    with TestClient(create_app(ApiSettings(mode="mp", target_mode="mp"), taxonomy_service=Service())) as client:
        missing = client.post("/v1/map", json=request)
        metadata = store_unchanged_mp_artifact(make_artifact(observation), taxonomy_release=1)
        covered = client.post("/v1/map", json=request)
    assert missing.json()["ok"] is False
    assert missing.json()["errors"] == ["taxonomy_mp_artifact_not_found"]
    assert covered.json()["ok"] is True
    assert covered.json()["mp_artifact"] == metadata


def test_release_parser_artifact_cannot_be_replaced(observation):
    original = store_unchanged_mp_artifact(make_artifact(observation), taxonomy_release=0)
    conflicting = make_artifact(observation).model_copy(update={"case_id": "case-2"})
    with pytest.raises((RuntimeError, ValueError), match="taxonomy_mp_artifact_mismatch"):
        store_unchanged_mp_artifact(conflicting, taxonomy_release=0)
    assert get_mp_artifact(original["artifact_id"]).public_dict() == original


def test_latest_formula_source_returns_complete_latest_parser_set(taxonomy_service, observation):
    assert list_latest_mp_formulas() == []

    older = store_unchanged_mp_artifact(make_artifact(observation), taxonomy_release=1)
    latest = store_unchanged_mp_artifact(make_artifact(observation), taxonomy_release=4)
    other = store_unchanged_mp_artifact(
        make_artifact(observation).model_copy(update={"parser_id": "aaa.other"}),
        taxonomy_release=2,
    )
    modern = store_unchanged_mp_artifact(
        make_artifact(observation).model_copy(update={"taxonomy": "mp_siem_28.0"}),
        taxonomy_release=9,
    )

    items = list_latest_mp_formulas()
    assert len(items) == 3
    by_identity = {(item["parser_id"], item["taxonomy"]): item for item in items}
    assert by_identity[(observation.parser.parser_id, "mp_siem_8.0")]["artifact_id"] == latest["artifact_id"]
    assert by_identity[(observation.parser.parser_id, "mp_siem_8.0")]["taxonomy_release"] == 4
    assert by_identity[(observation.parser.parser_id, "mp_siem_28.0")]["artifact_id"] == modern["artifact_id"]
    assert by_identity[("aaa.other", "mp_siem_8.0")]["artifact_id"] == other["artifact_id"]
    assert older["artifact_id"] not in {item["artifact_id"] for item in items}
    for item in items:
        assert item["formula"] == FORMULA.decode("utf-8")
        assert item["formula_sha256"] == hashlib.sha256(FORMULA).hexdigest()
        assert set(item) == {"artifact_id", "parser_id", "taxonomy_release", "taxonomy", "formula_sha256", "formula"}

    with TestClient(create_app(ApiSettings(mode="mp", target_mode="mp"), taxonomy_service=taxonomy_service)) as client:
        response = client.get("/v1/mp-artifacts/latest-formulas")
    assert response.status_code == 200
    assert response.json() == {"ok": True, "items": items, "total": 3}


def test_artifact_api_downloads_exact_bytes_and_package(taxonomy_service, observation):
    metadata = store_unchanged_mp_artifact(make_artifact(observation), taxonomy_release=0)
    artifact_id = metadata["artifact_id"]
    with TestClient(create_app(ApiSettings(mode="mp", target_mode="mp"), taxonomy_service=taxonomy_service)) as client:
        listed = client.get(f"/v1/mp-artifacts?runtime_run_id={RUNTIME_RUN_ID}")
        detail = client.get(f"/v1/mp-artifacts/{artifact_id}")
        formula = client.get(f"/v1/mp-artifacts/{artifact_id}/formula.xp")
        graph = client.get(f"/v1/mp-artifacts/{artifact_id}/formulas_graph.json")
        validation = client.get(f"/v1/mp-artifacts/{artifact_id}/validation.json")
        package = client.get(f"/v1/mp-artifacts/{artifact_id}/package.zip")
        repeated = client.get(f"/v1/mp-artifacts/{artifact_id}/package.zip")
        missing = client.get("/v1/mp-artifacts/missing")

    assert listed.json()["items"] == [metadata]
    assert detail.json()["artifact"] == metadata
    assert formula.content == FORMULA
    assert formula.headers["x-artifact-sha256"] == hashlib.sha256(FORMULA).hexdigest()
    assert graph.content == GRAPH
    assert validation.json()["ok"] is True
    assert package.content == repeated.content == artifact_package(get_mp_artifact(artifact_id))
    with zipfile.ZipFile(io.BytesIO(package.content)) as archive:
        assert set(archive.namelist()) == {"formula.xp", "formulas_graph.json", "manifest.json", "validation.json"}
        assert archive.read("formula.xp") == FORMULA
        assert archive.read("formulas_graph.json") == GRAPH
    assert missing.status_code == 404
    assert missing.json()["detail"]["error"] == "taxonomy_mp_artifact_not_found"
