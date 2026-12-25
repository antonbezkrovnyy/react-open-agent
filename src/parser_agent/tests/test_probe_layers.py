import pytest

from parser_agent.domain.models.errors import explain_error
from parser_agent.engine import build_snapshot, dispatch, execute_component, execute_parser, validate_snapshot
from parser_agent.domain import (
    Atom,
    Composite,
    EvidenceCase,
    FieldSpec,
    Literal,
    ParserDefinition,
    SourceRef,    make_layer,
)


RAW = '<123> {"event":{"payload":"denied"}} %ASA-4-106100'


def probe_snapshot(include_suffix=True, duplicate_suffix=False):
    layers = [
        make_layer(
            id="syslog",
            source="$raw",
            composite="SYSLOG_PREFIX",
            mode="probe",
        ),
        make_layer(
            id="json",
            source=SourceRef(layer="syslog", path="/$remainder"),
            kind="codec",
            codec="json",
            mode="probe",
        ),
        make_layer(
            id="action",
            source=SourceRef(layer="json", path="/event/payload"),
            composite="ACTION_VALUE",
        ),
    ]
    if include_suffix:
        layers.append(make_layer(
            id="asa",
            source=SourceRef(layer="json", path="/$remainder"),
            composite="ASA_SUFFIX",
        ))
    if duplicate_suffix:
        layers.append(make_layer(
            id="asa_duplicate",
            source=SourceRef(layer="json", path="/$remainder"),
            composite="ASA_SUFFIX",
        ))
    parser = ParserDefinition(
        parser_id="test.probe_dag",
        family="test",
        layers=layers,
        required_fields=["pri", "action", "severity", "msg_id"],
        record_schema=[
            FieldSpec(name="pri", source="$.pri", type="integer", description="Syslog PRI"),
            FieldSpec(name="action", source="$.action", description="Nested action"),
            FieldSpec(name="severity", source="$.severity", type="integer", description="ASA severity"),
            FieldSpec(name="msg_id", source="$.msg_id", description="ASA message ID"),
            FieldSpec(name="event", source="$.event", type="json", required=False, description="JSON event branch"),
        ],
        evidence=[EvidenceCase(raw=RAW, expected={
            "pri": "123",
            "action": "denied",
            "severity": "4",
            "msg_id": "106100",
        })],
        negative_evidence=['<123> {"event":BAD} %ASA-4-106100'],
        description="Syslog prefix, JSON middle and ASA suffix",
    )
    return build_snapshot(
        literals=[
            Literal(name="LANGLE", values=["<"], description="Left angle", negative_examples=[">"]),
            Literal(name="RANGLE", values=[">"], description="Right angle", negative_examples=["<"]),
            Literal(name="SPACE", values=[" "], description="One space", negative_examples=["\t"]),
            Literal(name="PERCENT", values=["%"], description="Percent marker", negative_examples=["!"]),
            Literal(name="ASA", values=["ASA"], description="ASA marker", negative_examples=["PIX"]),
            Literal(name="DASH", values=["-"], description="Dash marker", negative_examples=["_"]),
            Literal(
                name="ACTION",
                values=["denied", "permitted"],
                description="Exact action values",
                negative_examples=["allow"],
            ),
        ],
        atoms=[
            Atom(
                name="PRI_VALUE",
                pattern=r"[0-9]{1,3}",
                description="Decimal PRI value",
                positive_examples=["123"],
                negative_examples=["abc"],
            ),
            Atom(
                name="SEVERITY",
                pattern=r"[0-7]",
                description="ASA severity",
                positive_examples=["4"],
                negative_examples=["9"],
            ),
            Atom(
                name="MSG_ID",
                pattern=r"[0-9]{6}",
                description="Six digit message ID",
                positive_examples=["106100"],
                negative_examples=["1"],
            ),
        ],
        composites=[
            Composite(
                name="SYSLOG_PREFIX",
                pattern="%{LANGLE}%{PRI_VALUE:pri}%{RANGLE}%{SPACE}",
                description="Syslog prefix with trailing space",
                positive_examples=["<123> "],
                negative_examples=["<123>"],
            ),
            Composite(
                name="ACTION_VALUE",
                pattern="%{ACTION:action}",
                description="Captures nested action",
                positive_examples=["denied"],
                negative_examples=["allow"],
            ),
            Composite(
                name="ASA_SUFFIX",
                pattern="%{SPACE}%{PERCENT}%{ASA}%{DASH}%{SEVERITY:severity}%{DASH}%{MSG_ID:msg_id}",
                description="ASA suffix with severity and message ID",
                positive_examples=[" %ASA-4-106100"],
                negative_examples=[" %PIX-4-106100"],
            ),
        ],
        parsers=[parser],
        family_descriptions={"test": "Probe layer tests"},
    )


def test_probe_layers_cover_json_prefix_and_suffix(postgres_registry):
    snapshot = probe_snapshot()
    report = validate_snapshot(snapshot)
    assert report["ok"] is True
    assert report["issues"] == []
    assert report["evidence"] == 1
    assert all(scope["ok"] for scope in report["scopes"].values())
    result = execute_parser(snapshot, snapshot.parsers[0], RAW)
    assert result["ok"] is True
    assert result["residual"] == ""
    assert result["captures"]["pri"] == "123"
    assert result["captures"]["action"] == "denied"
    assert result["captures"]["severity"] == "4"
    assert result["captures"]["msg_id"] == "106100"
    assert [entry["mode"] for entry in result["trace"]] == ["probe", "probe", "fullmatch", "fullmatch"]

    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["ok"] is True
    active = postgres_registry.load_active()
    assert dispatch(active, RAW)["status"] == "covered"
    assert dispatch(active, '<123> {"event":BAD} %ASA-4-106100')["status"] == "unknown"


def test_probe_rejects_missing_suffix_and_uncovered_remainder():
    snapshot = probe_snapshot()
    missing_suffix = '<123> {"event":{"payload":"denied"}}'
    result = execute_parser(snapshot, snapshot.parsers[0], missing_suffix)
    assert result["ok"] is False
    assert result["failed_layer"] == "asa"

    without_suffix_layer = probe_snapshot(include_suffix=False)
    result = execute_parser(without_suffix_layer, without_suffix_layer.parsers[0], RAW)
    assert result["ok"] is False
    assert result["error"].startswith("uncovered_probe_remainder")  # код из каталога, суффикс — имя слоя
    assert result["error"] == "uncovered_probe_remainder:json"
    assert result["failed_layer"] == "json"
    spec = explain_error(result["error"])
    assert spec is not None and spec.code == "uncovered_probe_remainder"
    assert spec.recovery


def test_probe_rejects_multiple_remainder_consumers():
    snapshot = probe_snapshot(duplicate_suffix=True)
    result = execute_parser(snapshot, snapshot.parsers[0], RAW)
    assert result["ok"] is False
    assert result["error"].startswith("ambiguous_remainder_consumers")  # код из каталога, суффикс — имя слоя
    assert result["error"] == "ambiguous_remainder_consumers:json"
    assert result["failed_layer"] == "json"
    spec = explain_error(result["error"])
    assert spec is not None and spec.code == "ambiguous_remainder_consumers"
    assert spec.recovery


def test_composite_probe_returns_exact_remainder():
    snapshot = build_snapshot(
        literals=[Literal(
            name="ACTION",
            values=["denied"],
            description="Exact action",
            negative_examples=["allow"],
        )],
        composites=[Composite(
            name="TREE_ACTION",
            pattern="%{ACTION:action}",
            description="Tree action prefix",
            positive_examples=["denied"],
            negative_examples=["allow"],
        )],
    )
    result = execute_component(snapshot, "TREE_ACTION", "denied extra", mode="probe")
    assert result["ok"] is True
    assert result["captures"] == {"action": "denied"}
    assert result["residual"] == " extra"
    assert result["span"] == [0, 6]


def test_probe_codec_capability_is_explicit():
    with pytest.raises(ValueError, match="supports only json"):
        make_layer(id="kv", source="$raw", kind="codec", codec="kv", mode="probe")
