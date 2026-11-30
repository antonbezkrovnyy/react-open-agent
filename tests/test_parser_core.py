import pytest

import corpus
import grok
import pipeline
import runtime
import storage
import tools
import validation
from schemas import (
    GrokLayer,
    GrokPattern,
    ParserDefinition,
    ParserResult,
    RecordField,
    Response,
    StructureLayer,
)


@pytest.fixture(autouse=True)
def research_database(tmp_path, monkeypatch):
    monkeypatch.setenv("RESEARCH_DB", str(tmp_path / "parser-core.db"))


def make_response(
    token: str = "WORD_ALPHA",
    definition: str = r"[A-Za-z]+",
    layer_pattern: str = "%{WORD_ALPHA:value}",
    positive: str = "alpha",
    negative: str = "123",
) -> Response:
    return Response(
        essence="word observation",
        structure=[StructureLayer(
            path="$.message",
            format="token",
            role="value",
            transform=None,
            confidence="observed",
        )],
        strategy=[],
        record_schema=[RecordField(
            name="value",
            category="dynamic",
            type="string",
            required=True,
            source="$.message",
        )],
        format_features=[],
        pitfalls=[],
        parser=ParserDefinition(
            kind="grok",
            patterns=[GrokPattern(
                name=token,
                definition=definition,
                description="single token",
                positive_examples=[positive],
                negative_examples=[negative],
            )],
            layers=[GrokLayer(name="message", source="raw", pattern=layer_pattern)],
        ),
    )


def save_response(response: Response, revision: int = 1, evidence: list[str] | None = None) -> dict:
    return storage.save_family(
        "example_family",
        revision,
        [pattern.model_dump(mode="json") for pattern in response.parser.patterns],
        [layer.model_dump(mode="json") for layer in response.parser.layers],
        [field.model_dump(mode="json") for field in response.record_schema],
        evidence or ["alpha"],
        {"summary": "example family"},
        {"summary": "example parser"},
        [constraint.model_dump(mode="json") for constraint in response.parser.constraints],
    )


def test_grok_requires_fullmatch_and_preserves_failed_input():
    matched = grok.run_grok(r"[A-Za-z]+", "alpha", {})
    failed = grok.run_grok(r"[A-Za-z]+", "alpha1", {})

    assert matched["ok"] is True
    assert matched["residual"] == ""
    assert failed["ok"] is False
    assert failed["residual"] == "alpha1"
    assert failed["error"].startswith("no_match")


def test_nested_grok_layers_pass_captures_to_the_next_layer():
    layers = [
        GrokLayer(name="envelope", source="raw", pattern="%{WORD_ALPHA:payload}"),
        GrokLayer(name="message", source="payload", pattern="%{WORD_ALPHA:value}"),
    ]

    result = grok.execute_parser(layers, {"WORD_ALPHA": r"[A-Za-z]+"}, "alpha")
    validation_result = grok.validate_result(
        ParserResult.model_validate(result),
        make_response().record_schema,
    )

    assert result["ok"] is True
    assert result["captures"] == {"payload": "alpha", "value": "alpha"}
    assert len(result["trace"]) == 2
    assert validation_result["ok"] is True


def test_validation_accepts_executed_and_persisted_response():
    response = make_response()
    assert save_response(response)["status"] == "saved"

    assert validation.check_response(response, "alpha") is None


def test_validation_rejects_unpersisted_response():
    problem = validation.check_response(make_response(), "alpha")

    assert problem is not None
    assert problem["error"] == "parser_not_persisted"


def test_validation_rejects_dynamic_field_with_unknown_structure_path():
    response = make_response()
    response.structure[0].path = "$"

    problem = validation.check_response(response, "alpha")

    assert problem is not None
    assert problem["error"] == "contract_source_mismatch"
    assert problem["details"]["invalid_sources"] == [{"field": "value", "source": "$.message"}]


def test_save_family_is_idempotent_and_rejects_conflicting_revision():
    response = make_response()

    assert save_response(response)["status"] == "saved"
    assert save_response(response)["status"] == "unchanged"
    conflict = save_response(response, evidence=["different"])

    assert conflict["ok"] is False
    assert conflict["error"] == "revision_exists_with_different_content"


def test_latest_dispatch_falls_back_to_historical_revision():
    alpha = make_response()
    digits = make_response(
        token="NUMBER_VALUE",
        definition=r"\d+",
        layer_pattern="%{NUMBER_VALUE:value}",
        positive="123",
        negative="alpha",
    )
    assert save_response(alpha, revision=1)["ok"] is True
    assert save_response(digits, revision=2, evidence=["123"])["ok"] is True

    latest = corpus.matching_parsers("123")
    historical = corpus.matching_parsers("alpha")

    assert [(item["family_id"], item["revision"]) for item in latest] == [("example_family", 2)]
    assert [(item["family_id"], item["revision"]) for item in historical] == [("example_family", 1)]


def test_generic_pipeline_probe_and_kv_codec_remain_available():
    probed = pipeline.probe_format("user:alice,action:allow")
    parsed = pipeline.try_parse(
        "kv",
        "user=alice,action=allow",
        {"pair_separator": ",", "key_value_separator": "="},
    )

    assert "kv" in {candidate["format"] for candidate in probed["candidates"]}
    assert parsed["ok"] is True
    assert parsed["fields"] == {"user": "alice", "action": "allow"}


def test_parser_contract_exposes_only_grok_and_pipeline():
    kinds = ParserDefinition.model_json_schema()["properties"]["kind"]["enum"]

    assert set(kinds) == {"grok", "pipeline"}


def test_research_toolset_excludes_archived_contours():
    names = {item.name for item in tools.TOOLS}
    archived = ("mp_", "normalization", "mapping", "taxonomy")

    assert not any(fragment in name for name in names for fragment in archived)


def test_runtime_rejects_archived_parser_target():
    family = {"target": "mp_text", "stages": [], "layers": [], "patterns": []}

    with pytest.raises(ValueError, match="unsupported_parser_target"):
        runtime.execute_family(family, "raw")
