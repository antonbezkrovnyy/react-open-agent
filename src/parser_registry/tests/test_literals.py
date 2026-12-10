import pytest

from parser_registry.engine import build_snapshot, dispatch, execute_component, execute_parser, validate_snapshot
from parser_registry.domain import Atom, Composite, EvidenceCase, FieldSpec, Literal, ParserDefinition, make_layer
from parser_registry.services.semantic import documents


def action_literal(values=None):
    return Literal(
        name="ASA_ACTION",
        values=values or ["denied", "permitted"],
        description="Exact action token in the observed ASA grammar",
        negative_examples=["allow", "Denied", "denied "],
    )


def action_snapshot():
    parser = ParserDefinition(
        parser_id="asa.action",
        family="asa",
        layers=[make_layer(id="root", kind="pattern", source="$raw", composite="ASA_ACTION_TEXT")],
        required_fields=["action"],
        record_schema=[FieldSpec(
            name="action",
            source="$.action",
            type="string",
            description="Observed action token",
        )],
        evidence=[
            EvidenceCase(raw="denied", expected={"action": "denied"}),
            EvidenceCase(raw="permitted", expected={"action": "permitted"}),
        ],
        negative_evidence=["allow"],
        description="Parses one exact ASA action token",
    )
    return build_snapshot(
        literals=[action_literal()],
        composites=[Composite(
            name="ASA_ACTION_TEXT",
            syntax="regex",
            pattern="%{ASA_ACTION:action}",
            description="Captures one ASA action",
            positive_examples=["denied", "permitted"],
            negative_examples=["allow"],
        )],
        parsers=[parser],
        family_descriptions={"asa": "ASA lexical examples"},
    )


def test_composite_syntax_must_be_explicit():
    snapshot = action_snapshot()
    implicit = Composite(
        name="ASA_ACTION_TEXT",
        pattern="%{ASA_ACTION:action}",
        description="Captures one ASA action",
        positive_examples=["denied", "permitted"],
        negative_examples=["allow"],
    )
    snapshot = snapshot.model_copy(update={"composites": [implicit]})
    report = validate_snapshot(snapshot)
    assert any(issue["error"] == "implicit_composite_syntax" for issue in report["issues"])
    explicit = snapshot.composites[0].model_copy(update={"syntax": "regex"})
    snapshot = build_snapshot(snapshot, composites=[explicit])
    report = validate_snapshot(snapshot)
    assert report["ok"] is True
    assert report["issues"] == []
    assert report["evidence"] == 2
    assert all(scope["ok"] for scope in report["scopes"].values())


def test_literal_fullmatch_and_composite_reference():
    snapshot = action_snapshot()
    assert execute_component(snapshot, "ASA_ACTION", "denied")["ok"] is True
    assert execute_component(snapshot, "ASA_ACTION", "permitted")["ok"] is True
    assert execute_component(snapshot, "ASA_ACTION", "Denied")["ok"] is False
    assert execute_component(snapshot, "ASA_ACTION", "denied ")["ok"] is False
    assert execute_parser(snapshot, snapshot.parsers[0], "permitted")["captures"] == {"action": "permitted"}
    assert dispatch(snapshot, "allow")["status"] == "unknown"
    report = validate_snapshot(snapshot)
    assert report["ok"] is True
    assert report["issues"] == []
    assert report["evidence"] == 2
    assert all(scope["ok"] for scope in report["scopes"].values())


def test_literal_values_are_escaped_without_regex_semantics():
    snapshot = build_snapshot(literals=[Literal(
        name="ARROW",
        values=["->", "."],
        description="Exact punctuation tokens",
        negative_examples=["=>", ".."],
    )])
    assert execute_component(snapshot, "ARROW", "->")["ok"] is True
    assert execute_component(snapshot, "ARROW", ".")["ok"] is True
    assert execute_component(snapshot, "ARROW", "a")["ok"] is False
    assert execute_component(snapshot, "ARROW", "..")["ok"] is False


def test_literal_contract_rejects_empty_duplicate_and_overlapping_values():
    with pytest.raises(ValueError):
        action_literal(values=[""])
    with pytest.raises(ValueError, match="unique"):
        action_literal(values=["denied", "denied"])
    with pytest.raises(ValueError, match="disjoint"):
        Literal(
            name="ASA_ACTION",
            values=["denied"],
            description="Exact action token",
            negative_examples=["denied"],
        )


def test_literal_shares_component_namespace():
    atom = Atom(
        name="ASA_ACTION",
        pattern="denied",
        description="Conflicting atom",
        positive_examples=["denied"],
        negative_examples=["allow"],
    )
    with pytest.raises(ValueError, match="component_names_must_be_unique"):
        build_snapshot(literals=[action_literal()], atoms=[atom])


def test_literal_is_visible_to_tools_and_semantic_documents(postgres_registry):
    from parser_registry.agent import tools as registry_tools

    snapshot = action_snapshot()
    saved = registry_tools.save_draft.invoke({
        "literals": [item.model_dump(mode="json") for item in snapshot.literals],
        "composites": [item.model_dump(mode="json") for item in snapshot.composites],
        "parsers": [item.model_dump(mode="json") for item in snapshot.parsers],
        "family_descriptions": snapshot.family_descriptions,
    })
    assert saved["ok"] is True
    assert registry_tools.publish_draft.invoke({"draft_id": saved["draft_id"]})["ok"] is True
    inspection = registry_tools.inspect.invoke({"raw": "denied"})
    assert inspection["status"] == "covered"
    assert inspection["literals"][0]["name"] == "ASA_ACTION"
    component = registry_tools.inspect.invoke({"raw": "denied", "component_name": "ASA_ACTION"})
    assert component["component_kind"] == "literal"
    assert component["component"]["values"] == ["denied", "permitted"]
    assert "parsers" not in component
    assert registry_tools.execute.invoke({"raw": "denied", "component_name": "ASA_ACTION"})["ok"] is True
    assert any(item["kind"] == "literal" and item["id"] == "ASA_ACTION" for item in documents(postgres_registry.load_active()))


def test_component_validation_does_not_need_probe_parsers(postgres_registry):
    from parser_registry.agent import tools as registry_tools

    snapshot = action_snapshot().model_copy(update={"parsers": []})
    saved = postgres_registry.save_draft(snapshot)
    components = registry_tools.validate_draft.invoke({"draft_id": saved["draft_id"], "scope": "components"})
    assert components["ok"] is True
    release = registry_tools.validate_draft.invoke({"draft_id": saved["draft_id"], "scope": "release"})
    assert release["ok"] is False
    assert any(issue["kind"] == "unreachable_component" for issue in release["issues"])


def test_literal_extension_publishes_new_release_and_preserves_history(postgres_registry):
    snapshot = action_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    first = postgres_registry.publish_draft(saved["draft_id"])
    assert first["ok"] is True
    assert first["version"] == 1
    assert postgres_registry.counts()["literals"] == 1

    active = postgres_registry.load_active()
    previous = active.literals[0]
    extended = previous.model_copy(update={"values": [*previous.values, "allowed"]})
    parser = active.parsers[0]
    replacement = parser.model_copy(update={
        "evidence": [*parser.evidence, EvidenceCase(raw="allowed", expected={"action": "allowed"})],
    })
    draft = build_snapshot(active, literals=[extended], parsers=[replacement])
    saved = postgres_registry.save_draft(draft)
    second = postgres_registry.publish_draft(saved["draft_id"])
    assert second["ok"] is True
    assert second["version"] == 2
    assert dispatch(postgres_registry.load_active(), "allowed")["status"] == "covered"
    assert postgres_registry.load_release(1).literals[0].values == previous.values
    assert len(postgres_registry.load_active().parsers[0].evidence) == 3
