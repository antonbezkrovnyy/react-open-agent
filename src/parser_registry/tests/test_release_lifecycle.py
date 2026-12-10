from parser_registry.engine import build_snapshot, unreachable_components, validate_snapshot
from parser_registry.domain import Atom, Composite, EvidenceCase, FieldSpec, Literal, ParserDefinition, make_layer


def release_snapshot():
    parser = ParserDefinition(
        parser_id="test.lifecycle",
        family="test",
        layers=[make_layer(id="root", composite="ACTION_VALUE")],
        required_fields=["action"],
        record_schema=[FieldSpec(name="action", source="$.action", description="Observed action")],
        evidence=[EvidenceCase(raw="denied", expected={"action": "denied"})],
        negative_evidence=["allow"],
        description="Minimal release lifecycle parser",
    )
    return build_snapshot(
        literals=[Literal(
            name="ACTION",
            values=["denied"],
            description="Exact action value",
            negative_examples=["allow"],
        )],
        composites=[Composite(
            name="ACTION_VALUE",
            syntax="regex",
            pattern="%{ACTION:action}",
            description="Captures action value",
            positive_examples=["denied"],
            negative_examples=["allow"],
        )],
        parsers=[parser],
        family_descriptions={"test": "Release lifecycle tests"},
    )


def test_stale_draft_is_rejected_without_changing_active_release(postgres_registry):
    first = postgres_registry.save_draft(release_snapshot())
    assert first["base_release"] == 0
    assert postgres_registry.publish_draft(first["draft_id"])["version"] == 1
    assert postgres_registry.get_draft(first["draft_id"])["base_release"] == 0

    active = postgres_registry.load_active()
    stale = build_snapshot(active, family_descriptions={"test": "Stale change"})
    stale_saved = postgres_registry.save_draft(stale)
    assert stale_saved["base_release"] == 1

    other = build_snapshot(active, family_descriptions={"test": "Another accepted change"})
    other_saved = postgres_registry.save_draft(other)
    assert postgres_registry.publish_draft(other_saved["draft_id"])["version"] == 2

    result = postgres_registry.publish_draft(stale_saved["draft_id"])
    assert result["ok"] is False
    assert result["error"] == "stale_draft"
    assert result["base_release"] == 1
    assert result["active_release"] == 2
    assert postgres_registry.load_active().version == 2
    assert postgres_registry.get_draft(stale_saved["draft_id"])["status"] == "stale"

    same_content_new_base = postgres_registry.save_draft(release_snapshot())
    assert same_content_new_base["base_release"] == 2
    assert same_content_new_base["draft_id"] != first["draft_id"]


def test_unreachable_components_block_publication_until_removed(postgres_registry):
    snapshot = build_snapshot(release_snapshot(), literals=[Literal(
        name="UNUSED_LITERAL",
        values=["x"],
        description="Unused literal",
        negative_examples=["y"],
    )], atoms=[Atom(
        name="UNUSED_ATOM",
        pattern="x",
        description="Unused atom",
        positive_examples=["x"],
        negative_examples=["y"],
    )], composites=[Composite(
        name="UNUSED_COMPOSITE",
        syntax="regex",
        pattern="%{UNUSED_ATOM}",
        description="Unused parent composite",
        positive_examples=["x"],
        negative_examples=["y"],
    )])
    report = validate_snapshot(snapshot)
    assert report["ok"] is False
    assert {issue["name"] for issue in report["issues"] if issue["kind"] == "unreachable_component"} == {
        "UNUSED_LITERAL", "UNUSED_ATOM", "UNUSED_COMPOSITE",
    }
    assert unreachable_components(snapshot) == [issue for issue in report["issues"] if issue["kind"] == "unreachable_component"]

    saved = postgres_registry.save_draft(snapshot)
    rejected = postgres_registry.publish_draft(saved["draft_id"])
    assert rejected["ok"] is False
    assert postgres_registry.load_active().version == 0

    cleaned = snapshot.model_copy(update={
        "literals": [item for item in snapshot.literals if item.name != "UNUSED_LITERAL"],
        "atoms": [],
        "composites": [item for item in snapshot.composites if item.name != "UNUSED_COMPOSITE"],
    })
    assert validate_snapshot(cleaned)["ok"] is True
    cleaned_saved = postgres_registry.save_draft(cleaned)
    published = postgres_registry.publish_draft(cleaned_saved["draft_id"])
    assert published["ok"] is True
    assert published["version"] == 1
    assert postgres_registry.load_active().literals[0].name == "ACTION"
