import hashlib

import pytest

from normalization_agent.domain.models.mp_parser import MpParserDefinition, MpParserSnapshot
from normalization_agent.domain.models.registry import (
    EvidenceCase,
    FieldDefinition,
    NormalizationDefinition,
    NormalizationSnapshot,
    Rule,
)
from normalization_agent.engine.normalize import normalize
from normalization_agent.engine.parser_contract import execute_parser_contract
from normalization_agent.engine.validate import validate_normalization

pytestmark = pytest.mark.mp

RAW = "<132>Feb 12 2023 13:00:30 host : %ASA-4-106100: denied"
FORMULA_SHA256 = "a" * 64
OBSERVATION = {"msgid": "106100", "time": "2023-02-12T13:00:30.000Z"}


def contract() -> MpParserSnapshot:
    return MpParserSnapshot.from_observation(
        parser_id="cisco_asa.syslog",
        family="cisco_asa",
        formula_sha256=FORMULA_SHA256,
        raw=RAW,
        observation=OBSERVATION,
    )


def profile() -> NormalizationSnapshot:
    return NormalizationSnapshot(
        normalization_fields=[
            FieldDefinition(name="message_id", type="string", description="Observed message identifier"),
            FieldDefinition(name="event_timestamp", type="timestamp", description="Observed event timestamp"),
        ],
        normalization_profiles=[NormalizationDefinition(
            parser_id="cisco_asa.syslog",
            parser_release=0,
            parser_schema_version=FORMULA_SHA256,
            rules=[
                Rule(name="message_id_direct", field="message_id", source="capture:$.msgid"),
                Rule(name="event_timestamp_direct", field="event_timestamp", source="capture:$.time"),
            ],
            required_fields=["message_id", "event_timestamp"],
            evidence=[EvidenceCase(raw=RAW, expected={
                "message_id": "106100",
                "event_timestamp": "2023-02-12T13:00:30.000Z",
            })],
        )],
    ).identified()


def test_mp_observation_normalizes_without_native_parser_definition():
    result = normalize(contract(), profile(), "cisco_asa.syslog", RAW, captures=OBSERVATION)

    assert result.ok is True
    assert result.captures == OBSERVATION
    assert result.normalized == {
        "message_id": "106100",
        "event_timestamp": "2023-02-12T13:00:30.000Z",
    }
    assert {item.field for item in result.lineage} == set(result.normalized)
    assert validate_normalization(contract(), profile()) == []


def test_mp_observation_rejects_another_raw_instead_of_reusing_evidence():
    snapshot = contract()
    parsed = execute_parser_contract(snapshot, snapshot.parsers[0], "another raw")
    assert parsed["error"] == "mp_observation_raw_mismatch"
    result = normalize(snapshot, profile(), "cisco_asa.syslog", "another raw")

    assert result.ok is False
    assert result.errors == ["parser_context_not_proven:mp_observation_raw_mismatch"]


def test_mp_observation_scope_is_closed_to_parser_fields():
    with pytest.raises(ValueError, match="mp_parser_observation_scope"):
        MpParserSnapshot.from_observation(
            parser_id="cisco_asa.syslog",
            family="cisco_asa",
            formula_sha256=FORMULA_SHA256,
            raw=RAW,
            observation={"msgid": "106100"},
        )


def test_mp_observation_map_supports_each_evidence_raw():
    snapshot = MpParserSnapshot.from_observation(
        parser_id="cisco_asa.syslog",
        family="cisco_asa",
        formula_sha256=FORMULA_SHA256,
        raw=RAW,
        observation=OBSERVATION,
        observations={RAW: OBSERVATION, "older raw": OBSERVATION},
    )
    parsed = execute_parser_contract(snapshot, snapshot.parsers[0], "older raw")
    assert parsed["ok"] is True and parsed["captures"] == OBSERVATION


def test_snapshot_supports_multiple_parser_profiles():
    second = MpParserDefinition.from_observation(
        parser_id="cisco.pix",
        family="cisco",
        formula_sha256="b" * 64,
        raw=RAW,
        observation=OBSERVATION,
    )
    snapshot = MpParserSnapshot.from_parsers([*contract().parsers, second])
    candidates = profile().model_copy(update={
        "normalization_profiles": [
            *profile().normalization_profiles,
            profile().normalization_profiles[0].model_copy(update={
                "parser_id": "cisco.pix",
                "parser_schema_version": "b" * 64,
            }),
        ],
    })
    assert validate_normalization(snapshot, candidates) == []


def test_mp_observation_evidence_cannot_be_replaced():
    parser = contract().parsers[0]
    with pytest.raises(ValueError, match="mp_parser_evidence_mismatch"):
        type(parser).model_validate({**parser.model_dump(mode="json"), "evidence": []})


@pytest.mark.db
def test_formula_revision_rebinds_after_replaying_all_evidence(postgres_registry, monkeypatch):
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from normalization_agent.config import ApiSettings
    from normalization_agent.entrypoints import api
    from normalization_agent.services.publication import publish_draft
    from normalization_agent.storage import drafts

    saved = drafts.save_draft(profile(), base_release=0, parser_release=0)
    published = publish_draft(saved["draft_id"], parser_snapshot=contract())
    assert published["ok"] is True

    class ParserHttp:
        def post(self, url, json):
            return SimpleNamespace(json=lambda: {
                "ok": True,
                "parser_id": "cisco_asa.syslog",
                "family": "cisco_asa",
                "formula_sha256": "b" * 64,
                "observation": OBSERVATION,
            })

        def close(self):
            return None

    monkeypatch.setattr(api.httpx, "Client", lambda **kwargs: ParserHttp())
    client = TestClient(api.create_app(
        ApiSettings(mode="mp"),
        research_runner=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("LLM must not be called")),
    ))
    with client:
        response = client.post("/v1/research", json={
            "raw": RAW,
            "parser_id": "cisco_asa.syslog",
            "context": {},
            "parser_family": "cisco_asa",
            "parser_formula_sha256": "b" * 64,
            "captures": OBSERVATION,
        })

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True
    assert body["decision"] == "rebind"
    assert body["active_release"] == 2
    assert body["normalization"]["normalized"] == {
        "message_id": OBSERVATION["msgid"],
        "event_timestamp": OBSERVATION["time"],
    }


def composition_profile() -> NormalizationSnapshot:
    base = profile()
    current = base.normalization_profiles[0]
    composed = current.model_copy(update={
        "mp_formula": "TEXT = 'Normalization-owned composition'",
        "mp_capture_map": {"severity": "numfield1"},
        "rules": [
            *current.rules,
            Rule(name="severity_direct", field="severity", source="capture:$.severity"),
        ],
        "required_fields": [*current.required_fields, "severity"],
        "evidence": [
            case.model_copy(update={"expected": {**case.expected, "severity": 4}})
            for case in current.evidence
        ],
    })
    return base.model_copy(update={
        "normalization_fields": [
            *base.normalization_fields,
            FieldDefinition(
                name="severity",
                type="integer",
                description="Observed syslog severity",
                allowed_values=list(range(8)),
            ),
        ],
        "normalization_profiles": [composed],
    }).identified()


def test_normalization_composition_adds_typed_capture_with_lineage():
    snapshot = composition_profile()

    def execute(composed, raw, parser_observation):
        assert composed.mp_capture_map == {"severity": "numfield1"}
        assert raw == RAW
        assert parser_observation == OBSERVATION
        return {"ok": True, "captures": {**OBSERVATION, "severity": 4}, "trace": []}

    result = normalize(contract(), snapshot, "cisco_asa.syslog", RAW, formula_executor=execute)
    assert result.ok is True
    assert result.normalized["severity"] == 4
    lineage = next(item for item in result.lineage if item.field == "severity")
    assert lineage.source_values == {"$.severity": 4}
    assert lineage.input_type == "integer"
    assert validate_normalization(contract(), snapshot, formula_executor=execute) == []


def test_normalization_composition_requires_official_executor():
    result = normalize(contract(), composition_profile(), "cisco_asa.syslog", RAW)
    assert result.ok is False
    assert result.errors == ["mp_formula_executor_required"]


@pytest.mark.parametrize(("update", "code"), [
    ({"mp_formula": " "}, "mp_formula_empty"),
    ({"mp_capture_map": {}}, "mp_capture_map_required"),
    ({"mp_formula": None}, "mp_formula_required"),
    ({"mp_capture_map": {"severity": "numfield1", "other": "numfield1"}}, "mp_capture_map_invalid"),
])
def test_normalization_composition_domain_invariants(update, code):
    payload = composition_profile().normalization_profiles[0].model_dump(mode="json")
    payload.update(update)
    with pytest.raises(ValueError, match=code):
        NormalizationDefinition.model_validate(payload)


def test_official_composition_replay_preserves_parser_observation(monkeypatch):
    from types import SimpleNamespace
    from normalization_agent.services.mp import runtime as mp_runtime

    observed = SimpleNamespace(
        status="normalized",
        raw_sha256=hashlib.sha256(RAW.encode("utf-8")).hexdigest(),
        actual_event={**OBSERVATION, "numfield1": 4},
        error=None,
        diagnostics=[],
    )

    class FakeSdk:
        def compile_formula(self, formula, config):
            return SimpleNamespace(ok=True, artifact=object(), errors=[], diagnostics=[])

        def replay(self, artifact, evidence, config):
            return SimpleNamespace(cases=[observed], errors=[], diagnostics=[])

    monkeypatch.setattr(mp_runtime, "config_from_env", lambda: object())
    monkeypatch.setattr(mp_runtime, "get_mp_siem_sdk", lambda: FakeSdk())
    composed = composition_profile().normalization_profiles[0]
    result = mp_runtime.execute_mp_formula(composed, RAW, OBSERVATION)
    assert result["ok"] is True
    assert result["captures"] == {**OBSERVATION, "severity": 4}

    observed.actual_event = {**OBSERVATION, "msgid": "changed", "numfield1": 4}
    changed = mp_runtime.execute_mp_formula(composed, RAW, OBSERVATION)
    assert changed["error"] == "mp_parser_observation_mismatch"

    observed.actual_event = {**OBSERVATION, "numfield1": 4, "unexpected": "value"}
    extra = mp_runtime.execute_mp_formula(composed, RAW, OBSERVATION)
    assert extra["error"] == "mp_normalization_scope_violation"

    observed.actual_event = dict(OBSERVATION)
    missing = mp_runtime.execute_mp_formula(composed, RAW, OBSERVATION)
    assert missing["error"] == "mp_capture_missing"

    reserved = composed.model_copy(update={"mp_capture_map": {"msgid": "numfield1"}})
    rejected = mp_runtime.execute_mp_formula(reserved, RAW, OBSERVATION)
    assert rejected["error"] == "mp_capture_map_invalid"
