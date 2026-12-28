import pytest

from parser_agent.engine import build_snapshot, dispatch, execute_parser, validate_snapshot
from parser_agent.domain import (
    Composite,
    EvidenceCase,
    FieldSpec,
    Literal,
    ParserDefinition,
    RegistrySnapshot,
    SourceRef,    make_layer,
)


RAW = '{"event":{"payload":"denied"},"meta":{"format":"text"}}'


def dag_snapshot(layers=None):
    parser = ParserDefinition(
        parser_id="test.json_dag",
        family="test",
        layers=layers or [
            make_layer(
                id="action",
                source=SourceRef(layer="json", path="/event/payload"),
                composite="ACTION_VALUE",
            ),
            make_layer(
                id="format",
                source=SourceRef(layer="json", path="/meta/format"),
                composite="FORMAT_VALUE",
            ),
            make_layer(id="json", source="$raw", kind="codec", codec="json"),
        ],
        required_fields=["action", "format"],
        record_schema=[
            FieldSpec(name="action", source="$.action", description="Extracted action"),
            FieldSpec(name="format", source="$.format", description="Extracted format"),
            FieldSpec(name="event", source="$.event", type="json", required=False, description="JSON event branch"),
            FieldSpec(name="meta", source="$.meta", type="json", required=False, description="JSON metadata branch"),
        ],
        evidence=[EvidenceCase(raw=RAW, expected={"action": "denied", "format": "text"})],
        negative_evidence=['{"event":{},"meta":{"format":"text"}}'],
        description="JSON root with two independent pattern branches",
    )
    return build_snapshot(
        literals=[
            Literal(
                name="ACTION",
                values=["denied", "permitted"],
                description="Exact action values",
                negative_examples=["allow"],
            ),
            Literal(
                name="TEXT",
                values=["text"],
                description="Exact text format marker",
                negative_examples=["xml"],
            ),
        ],
        composites=[
            Composite(
                name="ACTION_VALUE",
                pattern="%{ACTION:action}",
                description="Captures action value",
                positive_examples=["denied"],
                negative_examples=["allow"],
            ),
            Composite(
                name="FORMAT_VALUE",
                pattern="%{TEXT:format}",
                description="Captures format value",
                positive_examples=["text"],
                negative_examples=["xml"],
            ),
        ],
        parsers=[parser],
        family_descriptions={"test": "Layer DAG tests"},
    )


def test_layers_execute_topologically_with_independent_json_branches():
    snapshot = dag_snapshot()
    result = execute_parser(snapshot, snapshot.parsers[0], RAW)
    assert result["ok"] is True
    assert result["captures"]["action"] == "denied"
    assert result["captures"]["format"] == "text"
    assert result["failed_layer"] is None
    assert [entry["layer"] for entry in result["trace"]] == ["json", "action", "format"]
    report = validate_snapshot(snapshot)
    assert report["ok"] is True
    assert report["issues"] == []
    assert report["evidence"] == 1
    assert all(scope["ok"] for scope in report["scopes"].values())
    assert dispatch(snapshot, RAW)["status"] == "covered"


def test_missing_and_wrong_type_sources_identify_failed_layer():
    snapshot = dag_snapshot()
    missing = '{"event":{},"meta":{"format":"text"}}'
    result = execute_parser(snapshot, snapshot.parsers[0], missing)
    assert result["ok"] is False
    assert result["failed_layer"] == "action"
    assert result["error"].startswith("missing_source_path")  # код из каталога, суффикс — путь
    assert result["error"] == "missing_source_path:/event/payload"

    parser = snapshot.parsers[0].model_copy(update={
        "layers": [
            make_layer(id="json", source="$raw", kind="codec", codec="json"),
            make_layer(
                id="action",
                source=SourceRef(layer="json", path="/event"),
                composite="ACTION_VALUE",
            ),
        ],
    })
    wrong_type = execute_parser(snapshot, parser, RAW)
    assert wrong_type["ok"] is False
    assert wrong_type["failed_layer"] == "action"
    assert wrong_type["error"].startswith("invalid_source_type")  # код из каталога, суффиксы — слой и ожидаемый тип
    assert wrong_type["error"] == "invalid_source_type:action:expected_string"


def test_array_source_path_executes():
    parser = ParserDefinition(
        parser_id="test.array_path",
        family="test",
        layers=[
            make_layer(id="json", source="$raw", kind="codec", codec="json"),
            make_layer(
                id="action",
                source=SourceRef(layer="json", path="/events/0/action"),
                composite="ACTION_VALUE",
            ),
        ],
        required_fields=["action"],
        record_schema=[
            FieldSpec(name="action", source="$.action", description="First action"),
            FieldSpec(name="events", source="$.events", type="json", required=False, description="Input events"),
        ],
        evidence=[EvidenceCase(
            raw='{"events":[{"action":"denied"}]}',
            expected={"action": "denied"},
        )],
        negative_evidence=['{"events":[]}'],
        description="Reads an action from the first array item",
    )
    snapshot = build_snapshot(
        literals=[Literal(
            name="ACTION",
            values=["denied"],
            description="Exact action",
            negative_examples=["allow"],
        )],
        composites=[Composite(
            name="ACTION_VALUE",
            pattern="%{ACTION:action}",
            description="Captures action",
            positive_examples=["denied"],
            negative_examples=["allow"],
        )],
        parsers=[parser],
        family_descriptions={"test": "Layer array test"},
    )
    result = execute_parser(snapshot, parser, '{"events":[{"action":"denied"}]}')
    assert result["ok"] is True
    assert result["captures"]["action"] == "denied"
    assert execute_parser(snapshot, parser, '{"events":[]}')["ok"] is False


def test_layer_contract_rejects_invalid_graphs_and_legacy_mixing():
    with pytest.raises(ValueError, match="source path must be empty or JSON Pointer"):
        SourceRef(layer="json", path="event.payload")
    with pytest.raises(ValueError, match="unknown_source_layer"):
        dag_snapshot(layers=[
            make_layer(id="json", source="$raw", kind="codec", codec="json"),
            make_layer(id="action", source=SourceRef(layer="missing", path="/x"), composite="ACTION_VALUE"),
        ])
    with pytest.raises(ValueError, match="invalid_layer_source"):
        dag_snapshot(layers=[
            make_layer(id="json", source="$raw", kind="codec", codec="json"),
            make_layer(id="action", source="$input", composite="ACTION_VALUE"),
        ])
    with pytest.raises(ValueError, match="layer_dependency_cycle"):
        dag_snapshot(layers=[
            make_layer(id="json", source="$raw", kind="codec", codec="json"),
            make_layer(id="a", source=SourceRef(layer="b", path="/x"), composite="ACTION_VALUE"),
            make_layer(id="b", source=SourceRef(layer="a", path="/x"), composite="ACTION_VALUE"),
        ])
    with pytest.raises(ValueError, match="layer ids must be unique"):
        dag_snapshot(layers=[
            make_layer(id="json", source="$raw", kind="codec", codec="json"),
            make_layer(id="json", source=SourceRef(layer="json", path="/event"), composite="ACTION_VALUE"),
        ])
    with pytest.raises(ValueError, match="parser requires layers"):
        ParserDefinition(
            parser_id="test.invalid_mix",
            family="test",
            layers=[],
            required_fields=["action"],
            evidence=[EvidenceCase(raw="denied", expected={"action": "denied"})],
            negative_evidence=["allow"],
        )


def test_parser_id_must_start_with_family():
    with pytest.raises(ValueError, match="parser_id_family_mismatch"):
        ParserDefinition(
            parser_id="test.orphan",
            family="other",
            layers=[make_layer(id="action", composite="ACTION_VALUE")],
            required_fields=["action"],
            evidence=[EvidenceCase(raw="denied", expected={"action": "denied"})],
            negative_evidence=["allow"],
        )


def test_component_validation_ignores_release_stamp_but_catches_pin_drift():
    from parser_agent.engine import component_validation_issues
    snapshot = dag_snapshot()
    base_issues = component_validation_issues(snapshot)
    assert component_validation_issues(snapshot.model_copy(update={"version": 7})) == base_issues
    drifted = snapshot.model_copy(update={
        "composites": [
            item.model_copy(update={"id": "0" * 64}) if item.name == "ACTION_VALUE" else item
            for item in snapshot.composites
        ],
    })
    assert {"kind": "structure", "error": "invalid_identity_or_dependency_pins"} in component_validation_issues(drifted)


def test_snapshot_rejects_duplicate_names_and_ids():
    base = dag_snapshot()
    duplicate_name_literal = Literal(
        name="ACTION_VALUE",
        values=["denied"],
        negative_examples=["allowed"],
    )
    with pytest.raises(ValueError) as duplicate_name:
        RegistrySnapshot.model_validate({
            **base.model_dump(mode="json"),
            "literals": [*base.model_dump(mode="json")["literals"], duplicate_name_literal.model_dump(mode="json")],
        })
    # код из каталога — префикс; суффикс — имя дубликата
    assert "duplicate_component_name" in str(duplicate_name.value)
    assert "duplicate_component_name:ACTION_VALUE" in str(duplicate_name.value)
    parser = base.parsers[0]
    with pytest.raises(ValueError) as duplicate_id:
        RegistrySnapshot(
            family_descriptions=base.family_descriptions,
            literals=base.literals,
            atoms=base.atoms,
            composites=base.composites,
            parsers=[parser, parser.model_copy(update={"description": "copy"})],
        )
    assert "duplicate_parser_id" in str(duplicate_id.value)
    assert "duplicate_parser_id:test.json_dag" in str(duplicate_id.value)


def test_layers_survive_postgres_publication(postgres_registry):
    snapshot = dag_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    published = postgres_registry.publish_draft(saved["draft_id"])
    assert published["ok"] is True
    active = postgres_registry.load_active()
    assert len(active.parsers[0].layers) == 3
    assert dispatch(active, RAW)["status"] == "covered"


def test_execute_parser_strips_trailing_crlf():
    """Trailing CR/LF on a raw line must not break pattern fullmatch semantics."""
    snapshot = dag_snapshot()
    parser = snapshot.parsers[0]
    plain = execute_parser(snapshot, parser, RAW)
    with_crlf = execute_parser(snapshot, parser, RAW + "\r\n")
    with_lf = execute_parser(snapshot, parser, RAW + "\n")
    assert plain["ok"] is True
    assert with_crlf["ok"] is True and with_crlf["captures"] == plain["captures"]
    assert with_crlf["raw"] == RAW
    assert with_lf["ok"] is True and with_lf["captures"] == plain["captures"]
