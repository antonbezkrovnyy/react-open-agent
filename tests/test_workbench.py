from parser_registry.domain import Atom, Composite, EvidenceCase, FieldSpec, Literal, ParserDefinition, RegistrySnapshot, SourceRef, make_layer
import parser_registry.services.workbench as registry_workbench


def snapshot():
    action = Literal(name="ACTION", values=["Deny"], negative_examples=["Allow"])
    space = Literal(name="SP", values=[" "], negative_examples=["_"])
    count = Atom(name="COUNT", pattern="[0-9]+", positive_examples=["12"], negative_examples=["many"])
    composites = [Composite(
        name=name,
        syntax=syntax,
        pattern="%{ACTION:action}%{SP}%{COUNT:count}",
        dependencies={"ACTION": "action-hash", "SP": "space-hash", "COUNT": "count-hash"},
        positive_examples=["Deny 12"],
        negative_examples=["Deny many"],
    ) for name, syntax in (("ACTION_COUNT_TREE", "tree"), ("ACTION_COUNT_REGEX", "regex"))]
    parser = ParserDefinition(
        parser_id="custom.event",
        family="custom",
        layers=[{"id": "root", "source": "$raw", "kind": "pattern", "mode": "fullmatch", "composite": "ACTION_COUNT_TREE"}],
        required_fields=["action", "count"],
        record_schema=[
            FieldSpec(name="action", source="$.action", type="string"),
            FieldSpec(name="count", source="$.count", type="integer"),
        ],
        evidence=[{"raw": "Deny 12", "expected": {"action": "Deny", "count": "12"}}],
        negative_evidence=["Allow 12"],
    )
    return RegistrySnapshot(version=3, family_descriptions={"custom": "Custom"}, literals=[action, space], atoms=[count], composites=composites, parsers=[parser])


def test_preview_executes_unsaved_component_change():
    current = snapshot()
    modified = current.atoms[0].model_copy(update={"pattern": "[0-9]{2}"})
    result = registry_workbench.preview(current, {"atoms": [modified]}, "Deny 12", component_name="ACTION_COUNT_TREE")
    assert result["result"]["ok"] is True
    assert result["result"]["captures"] == {"action": "Deny", "count": "12"}
    assert result["state_hash"] != current.content_hash()
    rejected = registry_workbench.preview(current, {"atoms": [modified]}, "Deny 1", component_name="ACTION_COUNT_TREE")
    assert rejected["result"]["ok"] is False


def test_component_preview_returns_matched_prefix_and_residual():
    result = registry_workbench.preview(snapshot(), {}, "Deny 12 trailing", component_name="ACTION_COUNT_TREE")
    assert result["result"]["ok"] is True
    assert result["result"]["matched"] == "Deny 12"
    assert result["result"]["residual"] == " trailing"
    assert result["result"]["captures"] == {"action": "Deny", "count": "12"}


def json_parser():
    current = snapshot()
    return current.parsers[0].model_copy(update={
        "layers": [
            make_layer(id="decode", source="$raw", kind="codec", codec="json"),
            make_layer(id="root", source=SourceRef(layer="decode", path="/message"), composite="ACTION_COUNT_TREE"),
        ],
        "evidence": [EvidenceCase(raw='{"message":"Deny 12"}', expected={"action": "Deny", "count": "12"})],
    })


def test_component_preview_decodes_json_source():
    result = registry_workbench.preview(snapshot(), {"parsers": [json_parser()]}, '{"message":"Deny 12 trailing"}', component_name="ACTION_COUNT_TREE")
    assert result["input"] == "Deny 12 trailing"
    assert result["result"]["ok"] is True
    assert result["result"]["matched"] == "Deny 12"
    assert result["result"]["residual"] == " trailing"


def test_parser_preview_highlights_decoded_json_source():
    result = registry_workbench.preview(snapshot(), {"parsers": [json_parser()]}, '{"message":"Deny 12"}', parser_id="custom.event")
    assert result["input"] == "Deny 12"
    assert result["result"]["ok"] is True
    assert result["result"]["matched"] == "Deny 12"
    assert result["result"]["captures"]["message"] == "Deny 12"


def test_codec_only_preview_infers_required_fields():
    parser = json_parser().model_dump(mode="json")
    parser["parser_id"] = "preview.codec"
    parser["layers"] = [parser["layers"][0]]
    parser["required_fields"] = []
    parser["record_schema"] = []
    result = registry_workbench.preview(snapshot(), {"parsers": [parser]}, '{"message":"Deny 12","source":"web-01","attempts":2,"success":true}', parser_id="preview.codec")
    assert result["result"]["ok"] is True
    assert result["result"]["captures"] == {"message": "Deny 12", "source": "web-01", "attempts": 2, "success": True}


def test_preview_accepts_literal_from_component_api():
    current = snapshot()
    literal = registry_workbench.component_items(current, "SP", "literal")
    result = registry_workbench.preview(current, {"literals": [literal]}, "Deny 12", component_name="ACTION_COUNT_TREE")
    assert result["result"]["ok"] is True


def test_preview_accepts_new_composite_before_evidence_configuration():
    result = registry_workbench.preview(snapshot(), {
        "composites": [{
            "name": "NEW_ROOT",
            "syntax": "tree",
            "pattern": "%{ACTION:action}%{SP}%{COUNT:count}",
            "positive_examples": [],
            "negative_examples": [],
        }],
    }, "Deny 12", component_name="NEW_ROOT")
    assert result["result"]["ok"] is True
    assert result["result"]["captures"]["count"] == "12"


def test_next_components_accepts_empty_new_editor_definition():
    result = registry_workbench.next_components(snapshot(), {"parsers": [{"parser_id": "", "family": "", "layers": []}]}, "Deny 12")
    assert result["residual"] == "Deny 12"
    assert any(item["name"] == "ACTION" for item in result["items"])


def test_next_components_prefer_composites_over_catch_all_atoms():
    current = snapshot()
    broad = Atom(name="REST_OF_LINE", pattern=r"\S[^\r\n]*", positive_examples=["Deny 12"], negative_examples=[" leading"])
    current = current.model_copy(update={"atoms": [*current.atoms, broad]})
    result = registry_workbench.next_components(current, {}, "Deny 12")
    assert result["items"][0]["kind"] == "composite"
    assert result["items"][0]["name"] == "ACTION_COUNT_TREE"


def test_next_components_suggests_only_anchored_residual_matches():
    result = registry_workbench.next_components(snapshot(), {}, "Deny 12 trailing", component_name="ACTION_COUNT_TREE")
    assert result["matched_current"] == "Deny 12"
    assert result["residual"] == " trailing"
    assert result["items"][0]["name"] == "SP"
    assert result["items"][0]["matched"] == " "
    assert result["complete"] is True


def test_next_components_advances_after_inserted_space():
    current = snapshot()
    root = current.composites[0].model_copy(update={"pattern": "%{ACTION:action}%{SP}"})
    result = registry_workbench.next_components(current, {"composites": [root]}, "Deny 12 trailing", component_name="ACTION_COUNT_TREE")
    assert result["residual"] == "12 trailing"
    assert result["items"][0]["name"] == "COUNT"
    assert result["items"][0]["matched"] == "12"


def test_next_components_reports_empty_residual():
    result = registry_workbench.next_components(snapshot(), {}, "Deny 12", component_name="ACTION_COUNT_TREE")
    assert result["done"] is True
    assert result["residual"] == ""
    assert result["items"] == []


def test_probe_finds_existing_composites_inside_raw():
    result = registry_workbench.probe_components(snapshot(), "noise Deny 12 suffix")
    assert result["complete"] is True
    assert {item["name"] for item in result["items"]} == {"ACTION_COUNT_TREE", "ACTION_COUNT_REGEX"}
    assert all(item["matched"] == "Deny 12" for item in result["items"])
    assert all(item["span"] == [6, 13] for item in result["items"])


def test_hybrid_search_combines_exact_and_semantic(monkeypatch):
    monkeypatch.setattr(registry_workbench, "semantic_search", lambda *args, **kwargs: {"mode": "semantic", "candidates": [{"kind": "atom", "id": "COUNT", "score": 0.8}]})
    result = registry_workbench.search_components(snapshot(), "count", mode="hybrid")
    item = result["items"][0]
    assert item["name"] == "COUNT"
    assert item["exact_score"] == 1.0
    assert item["semantic_score"] == 0.8
    assert item["match"] == "hybrid"
    assert item["parsers_count"] == 1
    assert item["composites_count"] == 2


def test_hybrid_search_uses_exact_results_when_provider_falls_back(monkeypatch):
    monkeypatch.setattr(registry_workbench, "semantic_search", lambda *args, **kwargs: {"mode": "lexical_fallback:RuntimeError", "candidates": [{"kind": "atom", "id": "COUNT", "score": 0.8}]})
    result = registry_workbench.search_components(snapshot(), "count", mode="hybrid")
    assert result["provider_mode"] == "lexical_fallback:RuntimeError"
    assert result["items"][0]["name"] == "COUNT"
    assert result["items"][0]["match"] == "exact"
    assert result["items"][0]["semantic_score"] is None


def test_analysis_separates_unrelated_probe_matches(monkeypatch):
    current = snapshot()
    unrelated = Composite(name="UNRELATED_PAIR", syntax="regex", pattern="%{COUNT:left}:%{COUNT:right}", positive_examples=["12:34"], negative_examples=["none"])
    current = current.model_copy(update={
        "literals": [*current.literals, Literal(name="COLON", values=[":"], negative_examples=[";"])],
        "composites": [*current.composites, unrelated],
    })

    def fake_search_many(snapshot, query, requests):
        return {"results": [{"candidates": [{"id": "custom", "score": 0.9}]}, {"candidates": [{"id": "custom.event", "score": 0.9}]}]}

    monkeypatch.setattr(registry_workbench, "semantic_search_many", fake_search_many)
    result = registry_workbench.analyze(current, "Deny 12:34")
    assert {item["name"] for item in result["components"]} == {"ACTION_COUNT_TREE"}
    assert {item["name"] for item in result["other_components"]} == {"ACTION_COUNT_REGEX", "UNRELATED_PAIR"}
    assert result["probe_complete"] is True


def test_analysis_uses_decoded_json_field(monkeypatch):
    monkeypatch.setattr(registry_workbench, "semantic_search_many", lambda *args, **kwargs: {"results": [{"candidates": [{"id": "custom", "score": 0.9}]}, {"candidates": [{"id": "custom.event", "score": 0.9}]}]})
    result = registry_workbench.analyze(snapshot(), '{"message":"noise Deny 12 suffix"}', codec="json", path="/message")
    assert result["input"] == "noise Deny 12 suffix"
    assert {item["name"] for item in result["components"]} == {"ACTION_COUNT_TREE"}
    assert {item["name"] for item in result["other_components"]} == {"ACTION_COUNT_REGEX"}
    assert result["components"][0]["span"] == [6, 13]


def test_analysis_reports_codec_source_error(monkeypatch):
    def fail_search(*args, **kwargs):
        raise AssertionError("semantic search must not run")

    monkeypatch.setattr(registry_workbench, "semantic_search_many", fail_search)
    result = registry_workbench.analyze(snapshot(), '{"message":"Deny 12"}', codec="json", path="/missing")
    assert result["input_error"] == "missing_source_path:/missing"
    assert result["components"] == []
