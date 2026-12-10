from types import SimpleNamespace

import yaml

from parser_registry.services.pack import export_pack
from parser_registry.domain import Atom, Composite, FieldSpec, Literal, ParserDefinition, RegistrySnapshot


def sample_snapshot():
    literal = Literal(name="TOKENS", values=["on", "0x0", "None", "Фев"], negative_examples=["off"])
    atom = Atom(name="HEX", pattern="0x[0-9a-f]+", positive_examples=["0x0"], negative_examples=["nope"])
    composite = Composite(
        name="ROOT",
        syntax="tree",
        pattern="%{TOKENS:marker}%{HEX:value}",
        dependencies={"TOKENS": "literal-hash", "HEX": "atom-hash"},
        positive_examples=["on0x0"],
        negative_examples=["nope"],
    )
    parser = ParserDefinition(
        parser_id="custom.event",
        family="custom",
        layers=[{"id": "root", "source": "$raw", "kind": "pattern", "mode": "fullmatch", "composite": "ROOT"}],
        required_fields=["marker", "value"],
        record_schema=[
            FieldSpec(name="marker", source="$.marker", type="string", role="terminal"),
            FieldSpec(name="value", source="$.value", type="hex", role="terminal"),
        ],
        evidence=[{"raw": "on0x0  disconnected", "expected": {"marker": "on", "value": "0x0"}}],
        negative_evidence=["not a match"],
        description="Пример события",
    )
    second = parser.model_copy(update={"parser_id": "custom.second"})
    other = parser.model_copy(update={"parser_id": "other.event", "family": "other"})
    return RegistrySnapshot(
        version=7,
        family_descriptions={"custom": "Пользовательские события", "other": "Другие события"},
        literals=[literal],
        atoms=[atom, Atom(name="UNRELATED", pattern="\\S+", positive_examples=["x"], negative_examples=[""])],
        composites=[composite],
        parsers=[parser, second, other],
    )


def research_records():
    return [
        SimpleNamespace(id=3, created_at="2026-12-03T12:00:00+00:00", response={"decision": "new_branch", "parser_id": "custom.event"}, report={"essence": "Пример"}),
        SimpleNamespace(id=4, created_at="2026-12-03T12:01:00+00:00", response={"decision": "new_branch", "parser_id": "other.event"}, report={"essence": "Другой"}),
        SimpleNamespace(id=5, created_at="2026-12-03T12:02:00+00:00", response={"decision": "new_branch", "parser_id": "custom.second"}, report={"essence": "Второй"}),
    ]


def feedback_records():
    return [
        {"id": 2, "category": "component_dsl", "summary": "Разбор", "evidence": ["on0x0  disconnected"], "blocking": False, "status": "resolved", "occurrences": 1, "resolution": "Проверено"},
        {"id": 5, "category": "component_dsl", "summary": "Несвязанная проблема", "evidence": ["other raw"], "blocking": False, "status": "open", "occurrences": 1, "resolution": None},
    ]


def test_yaml_pack_contains_only_selected_parser_and_dependency_closure():
    snapshot = sample_snapshot()
    document = export_pack(snapshot, research_records(), feedback_records(), parser_id="custom.event")
    loaded = yaml.safe_load(document)

    assert loaded["pack_format"] == "parser-pack-v1"
    assert loaded["source"]["release"] == 7
    assert loaded["source"]["content_hash"] == snapshot.content_hash()
    assert loaded["selection"] == {"mode": "parser", "parser_id": "custom.event"}
    assert loaded["family_descriptions"] == {"custom": "Пользовательские события"}
    assert [item["name"] for item in loaded["literals"]] == ["TOKENS"]
    assert [item["name"] for item in loaded["atoms"]] == ["HEX"]
    assert [item["name"] for item in loaded["composites"]] == ["ROOT"]
    assert [item["parser_id"] for item in loaded["parsers"]] == ["custom.event"]
    assert loaded["literals"][0]["values"] == ["on", "0x0", "None", "Фев"]
    assert all(isinstance(value, str) for value in loaded["literals"][0]["values"])
    assert loaded["parsers"][0]["evidence"][0]["raw"] == "on0x0  disconnected"
    assert [item["source_id"] for item in loaded["research"]] == [3]
    assert [item["id"] for item in loaded["feedback"]] == [2]
    assert "pattern: |-" in document
    assert "&id" not in document
    assert "other.event" not in document
    assert "UNRELATED" not in document
    assert export_pack(snapshot, research_records(), feedback_records(), parser_id="custom.event").split("pack_hash: ", 1)[1] == document.split("pack_hash: ", 1)[1]


def test_selected_yaml_pack_rebuilds_standalone_snapshot():
    snapshot = sample_snapshot()
    loaded = yaml.safe_load(export_pack(snapshot, research_records(), feedback_records(), parser_id="custom.event"))
    restored = RegistrySnapshot.model_validate({
        "version": loaded["source"]["release"],
        **{key: loaded[key] for key in ("family_descriptions", "literals", "atoms", "composites", "parsers")},
    })
    assert restored.version == 7
    assert len(restored.parsers) == 1
    assert restored.parsers[0].parser_id == "custom.event"
    assert restored.composites[0].dependencies == {"TOKENS": "literal-hash", "HEX": "atom-hash"}
    assert restored.content_hash() != snapshot.content_hash()


def test_family_pack_contains_all_family_parsers_without_duplicates():
    snapshot = sample_snapshot()
    loaded = yaml.safe_load(export_pack(snapshot, research_records(), feedback_records(), family="custom"))
    assert loaded["selection"] == {"mode": "family", "family": "custom"}
    assert [item["parser_id"] for item in loaded["parsers"]] == ["custom.event", "custom.second"]
    assert [item["name"] for item in loaded["atoms"]] == ["HEX"]
    assert [item["name"] for item in loaded["composites"]] == ["ROOT"]
    assert [item["source_id"] for item in loaded["research"]] == [3, 5]
    assert loaded["family_descriptions"] == {"custom": "Пользовательские события"}
    assert all(item["family"] == "custom" for item in loaded["parsers"])


def test_export_requires_one_known_selection():
    snapshot = sample_snapshot()
    assert export_pack(snapshot, [], [], parser_id="missing.event") is None
    assert export_pack(snapshot, [], [], family="missing") is None
    assert export_pack(snapshot, [], []) is None
    assert export_pack(snapshot, [], [], parser_id="custom.event", family="custom") is None
