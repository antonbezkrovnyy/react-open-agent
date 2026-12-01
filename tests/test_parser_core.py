import json
import sys

import pytest

import corpus
import grok
import pipeline
import registry_quality
import runtime
import semantic
import storage
import tools
import validation
from schemas import (
    FieldConstraint,
    GrokLayer,
    GrokPattern,
    Observation,
    ParserBaseline,
    ParserDefinition,
    ParserReference,
    ParserResult,
    RecordField,
    Response,
    StructureLayer,
)


@pytest.fixture(autouse=True)
def research_database(tmp_path, monkeypatch):
    monkeypatch.setenv("RESEARCH_DB", str(tmp_path / "parser-core.db"))
    monkeypatch.setattr(tools.semantic, "index_family", lambda *args: None)
    monkeypatch.setattr(tools.semantic, "index_grok", lambda *args: None)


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


def family_arguments(response: Response, family_id: str, evidence: list[str]) -> dict:
    return {
        "family_id": family_id,
        "revision": 1,
        "patterns": [pattern.model_dump(mode="json") for pattern in response.parser.patterns],
        "layers": [layer.model_dump(mode="json") for layer in response.parser.layers],
        "record_schema": [field.model_dump(mode="json") for field in response.record_schema],
        "evidence": evidence,
        "family_description": {
            "summary": "example family",
            "event_semantics": "example event",
            "envelope_and_payload": "raw payload",
            "dispatch": "value",
            "applicability": "matching RAW",
            "exclusions": "non-matching RAW",
        },
        "parser_description": {
            "summary": "example parser",
            "input_contract": "raw input",
            "layering": "single layer",
            "output_contract": "value capture",
            "revision_reason": "baseline test",
            "regression_and_limitations": "test evidence",
        },
        "constraints": [rule.model_dump(mode="json") for rule in response.parser.constraints],
    }


def test_validation_accepts_historical_revision():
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

    assert validation.check_response(alpha, "alpha") is None


def test_persistence_error_contains_closest_family_and_diff():
    assert save_response(make_response())["ok"] is True
    candidate = make_response(
        definition=r"[A-Za-z][A-Za-z0-9]*",
        negative="!!!",
    )

    problem = validation.check_response(candidate, "alpha")

    assert problem is not None
    assert problem["error"] == "parser_not_persisted"
    assert problem["details"]["comparison_scope"] == "all_revisions"
    closest = problem["details"]["closest_matches"][0]
    assert closest["family_id"] == "example_family"
    assert closest["revision"] == 1
    assert closest["differences"][0]["field"] == "patterns"
    assert "[A-Za-z]+" in closest["differences"][0]["stored"]
    assert "[A-Za-z][A-Za-z0-9]*" in closest["differences"][0]["received"]


def test_probe_atomic_value_types():
    cases = {
        "192.0.2.1": "ipv4",
        "192.0.2.1:443": "ip_port",
        "aa:bb:cc:dd:ee:ff": "mac",
        "alpha via TLS tunnel": "via_suffix",
        '{"a":1}': "json",
    }
    for value, expected_format in cases.items():
        formats = {
            candidate["format"]
            for candidate in pipeline.probe_format(value)["candidates"]
        }
        assert expected_format in formats, value


def test_extraction_quality_rejects_opaque_terminal_values():
    family = {
        "record_schema": [{
            "name": "message",
            "category": "dynamic",
            "type": "string",
            "required": True,
            "source": "$.message",
        }]
    }

    issues = registry_quality.extraction_quality_issues(
        family,
        {"message": "192.0.2.1:443"},
    )
    assert issues[0]["error"] == "structured_terminal_bypass"
    assert issues[0]["candidates"][0]["format"] == "ip_port"
    assert registry_quality.extraction_quality_issues(
        family,
        {"message": "alpha via TLS tunnel"},
    )[0]["candidates"][0]["format"] == "via_suffix"
    assert registry_quality.extraction_quality_issues(family, {"message": "alpha"}) == []


def test_validation_rejects_opaque_ip_terminal():
    response = make_response(definition=".+", negative="")
    assert save_response(response)["ok"] is True

    problem = validation.check_response(response, "192.0.2.1:443")

    assert problem is not None
    assert problem["error"] == "structured_terminal_bypass"
    assert problem["details"]["issues"][0]["candidates"][0]["format"] == "ip_port"


def test_validation_allows_explicit_ipv4_and_unstructured_text():
    explicit = make_response(definition=".+", negative="")
    explicit.record_schema[0].type = "ipv4"
    assert save_response(explicit)["ok"] is True
    assert validation.check_response(explicit, "192.0.2.1") is None

    unstructured = make_response(definition="[A-Za-z]+", negative="123")
    assert save_response(unstructured, revision=2)["ok"] is True
    assert validation.check_response(unstructured, "alpha") is None


def test_validation_rejects_broad_terminal_capture():
    response = make_response(definition=".+", negative="")
    assert save_response(response)["ok"] is True

    problem = validation.check_response(response, "alpha")

    assert problem is not None
    assert problem["error"] == "structured_terminal_bypass"
    assert problem["details"]["issues"][0]["reason"] == "broad_terminal_capture"


def test_broad_capture_is_allowed_for_intermediate_payload():
    family = {
        "patterns": [
            {"name": "BARE", "definition": ".+"},
            {"name": "ACTION", "definition": "[A-Za-z]+"},
        ],
        "layers": [
            {"name": "envelope", "source": "raw", "pattern": "%{BARE:message}"},
            {"name": "message", "source": "message", "pattern": "%{ACTION:action}"},
        ],
        "record_schema": [
            {"name": "message", "category": "dynamic", "type": "string", "required": True, "source": "$.message"},
            {"name": "action", "category": "dynamic", "type": "string", "required": True, "source": "$.action"},
        ],
    }

    assert registry_quality.extraction_quality_issues(
        family,
        {"message": "alpha", "action": "alpha"},
    ) == []


def test_validation_rejects_transport_suffix_bypass():
    response = make_response(definition=".+", negative="")
    assert save_response(response)["ok"] is True

    problem = validation.check_response(response, "alpha via TLS tunnel")

    assert problem is not None
    assert problem["error"] == "structured_terminal_bypass"
    assert problem["details"]["issues"][0]["candidates"][0]["format"] == "via_suffix"


def test_save_parser_family_rejects_opaque_ip_terminal():
    response = make_response(definition=".+", negative="")

    result = tools.save_parser_family.invoke(family_arguments(response, "new_family", ["192.0.2.1:443"]))

    assert result["ok"] is False
    assert result["error"] == "structured_terminal_bypass"
    assert storage.get_family("new_family")["ok"] is False


def test_save_grok_rejects_invalid_examples_before_persistence():
    result = storage.save_grok("BROKEN", r"[A-Za-z]+", "letters", ["123"], ["alpha"])

    assert result["ok"] is False
    assert result["error"] == "grok_pattern_validation_failed"
    assert storage.get_grok("BROKEN")["ok"] is False


def test_save_grok_allows_valid_metadata_repair_with_same_definition():
    first = storage.save_grok("LETTERS", r"[A-Za-z]+", "initial", ["alpha"], ["123"])
    repaired = storage.save_grok(
        "LETTERS",
        r"[A-Za-z]+",
        "repaired",
        ["alpha", "beta"],
        ["123", "456"],
    )

    assert first["status"] == "saved"
    assert repaired["status"] == "updated"
    stored = storage.get_grok("LETTERS")["pattern"]
    assert stored["description"] == "repaired"
    assert stored["positive_examples"] == ["alpha", "beta"]


def test_save_parser_family_rejects_failed_evidence_before_persistence():
    result = tools.save_parser_family.invoke(family_arguments(make_response(), "new_family", ["123"]))

    assert result["ok"] is False
    assert result["error"] == "grok_evidence_validation_failed"
    assert storage.get_family("new_family")["ok"] is False


def test_save_parser_family_enforces_supplied_baseline():
    response = make_response()
    arguments = family_arguments(response, "new_family", ["alpha"])
    arguments["baseline"] = ParserBaseline(
        kind="grok",
        layers=response.parser.layers,
        patterns={pattern.name: pattern.definition for pattern in response.parser.patterns},
        observations=[Observation(raw="123")],
    ).model_dump(mode="json")

    result = tools.save_parser_family.invoke(arguments)

    assert result["ok"] is False
    assert result["error"] == "grok_evidence_validation_failed"
    assert result["details"]["baseline"]["ok"] is False


def test_save_parser_family_rejects_cross_family_overlap_in_both_directions():
    assert save_response(make_response())["ok"] is True
    candidate = make_response(
        token="OTHER_ALPHA",
        layer_pattern="%{OTHER_ALPHA:value}",
    )

    result = tools.save_parser_family.invoke(family_arguments(candidate, "other_family", ["beta"]))

    assert result["ok"] is False
    assert result["error"] == "cross_family_overlap"
    directions = {item["direction"] for item in result["details"]["overlaps"]}
    assert directions == {"candidate_matches_existing_evidence", "existing_matches_candidate_evidence"}
    assert storage.get_family("other_family")["ok"] is False


def test_dispatch_constraints_allow_disjoint_families():
    existing = make_response()
    existing.parser.constraints = [FieldConstraint(field="value", equals="alpha", description="alpha only")]
    assert save_response(existing)["ok"] is True
    candidate = make_response(
        token="OTHER_ALPHA",
        layer_pattern="%{OTHER_ALPHA:value}",
        positive="beta",
    )
    candidate.parser.constraints = [FieldConstraint(field="value", equals="beta", description="beta only")]

    result = tools.save_parser_family.invoke(family_arguments(candidate, "other_family", ["beta"]))

    assert result["ok"] is True
    assert result["status"] == "saved"


def test_registry_audit_finds_legacy_invalid_pattern():
    with storage.db_connect() as connection:
        connection.execute(
            "INSERT INTO grok_patterns (name, definition, description, positive_examples_json, "
            "negative_examples_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("LEGACY_BROKEN", r"[A-Za-z]+", "legacy", '["123"]', '["alpha"]', "now"),
        )

    issues = registry_quality.grok_registry_issues()

    assert any(issue.startswith("positive_example_failed:LEGACY_BROKEN") for issue in issues)
    assert any(issue.startswith("negative_example_matched:LEGACY_BROKEN") for issue in issues)


def test_ambiguous_family_matches_requires_two_distinct_families():
    assert corpus.ambiguous_family_matches([
        {"family_id": "one", "revision": 2},
        {"family_id": "one", "revision": 1},
    ]) is False
    assert corpus.ambiguous_family_matches([
        {"family_id": "one", "revision": 1},
        {"family_id": "two", "revision": 1},
    ]) is True


def run_corpus_with_matches(monkeypatch, tmp_path, matches):
    source = tmp_path / "raw.log"
    source.write_text("alpha\n", encoding="utf-8")
    results = iter(matches)
    monkeypatch.setattr(corpus, "make_agent", lambda: object())
    monkeypatch.setattr(corpus, "matching_parsers", lambda raw, dispatch="flat": next(results))
    monkeypatch.setattr("sys.argv", ["corpus.py", str(source)])
    corpus.main()


def test_corpus_verify_rejects_ambiguous_dispatch(monkeypatch, tmp_path):
    covered = [{"family_id": "one", "revision": 1, "captures": 1}]
    ambiguous = [
        {"family_id": "one", "revision": 1, "captures": 1},
        {"family_id": "two", "revision": 1, "captures": 1},
    ]

    with pytest.raises(RuntimeError, match="ambiguous"):
        run_corpus_with_matches(monkeypatch, tmp_path, [covered, ambiguous])

    assert storage.list_feedback()["feedback"][0]["category"] == "ambiguous_family_match"
    summary = json.loads((tmp_path / "parser-core.summary.json").read_text(encoding="utf-8"))
    assert summary["ok"] is False
    assert summary["ambiguous_lines"][0]["line"] == 1


def test_corpus_rejects_invalid_grok_registry(monkeypatch, tmp_path):
    with storage.db_connect() as connection:
        connection.execute(
            "INSERT INTO grok_patterns (name, definition, description, positive_examples_json, "
            "negative_examples_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            ("LEGACY_BROKEN", r"[A-Za-z]+", "legacy", '["123"]', '["456"]', "now"),
        )
    covered = [{"family_id": "one", "revision": 1, "captures": 1}]

    with pytest.raises(RuntimeError, match="Grok Registry validation failed"):
        run_corpus_with_matches(monkeypatch, tmp_path, [covered, covered])

    assert storage.list_feedback()["feedback"][0]["category"] == "grok_registry_validation_failed"


def test_corpus_continues_after_observation_dispatch_error(monkeypatch, tmp_path):
    source = tmp_path / "resilient.log"
    source.write_text("alpha\nbeta\n", encoding="utf-8")
    covered = [{"family_id": "example_family", "revision": 1, "captures": 1}]
    monkeypatch.setattr(corpus, "make_agent", lambda: object())

    def dispatch(raw, dispatch="flat"):
        if raw == "alpha":
            raise RuntimeError("temporary model failure")
        return covered

    monkeypatch.setattr(corpus, "matching_parsers", dispatch)
    monkeypatch.setattr(sys, "argv", ["corpus.py", str(source)])

    with pytest.raises(RuntimeError, match="temporary model failure"):
        corpus.main()

    summary = json.loads((tmp_path / "parser-core.summary.json").read_text(encoding="utf-8"))
    progress = [
        json.loads(line)
        for line in (tmp_path / "parser-core.progress.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert summary["ok"] is False
    assert summary["total_lines"] == 2
    assert summary["uncovered_lines"] == []
    assert {failure["line"] for failure in summary["failures"]} == {1}
    assert any(event.get("line") == 2 and event["status"] == "covered" for event in progress)
    assert storage.list_feedback()["feedback"][0]["blocking"] is True


def test_corpus_continues_after_model_observation_error(monkeypatch, tmp_path):
    source = tmp_path / "model-error.log"
    source.write_text("alpha\nbeta\n", encoding="utf-8")
    covered = [{"family_id": "example_family", "revision": 1, "captures": 1}]
    matches = iter([[], [], [], covered])
    monkeypatch.setattr(corpus, "matching_parsers", lambda *args, **kwargs: next(matches))
    monkeypatch.setattr(corpus, "make_agent", lambda: object())

    def observe(agent, raw, model_metrics, **kwargs):
        model_metrics["model_calls"] += 1
        model_metrics["input_tokens"] += 100
        model_metrics["output_tokens"] += 20
        model_metrics["total_tokens"] += 120
        if raw == "alpha":
            raise RuntimeError("temporary model failure")
        return make_response(), 42

    monkeypatch.setattr(corpus, "run_observation", observe)
    monkeypatch.setattr(sys, "argv", ["corpus.py", str(source)])

    with pytest.raises(RuntimeError, match="temporary model failure"):
        corpus.main()

    summary = json.loads((tmp_path / "parser-core.summary.json").read_text(encoding="utf-8"))
    progress = [
        json.loads(line)
        for line in (tmp_path / "parser-core.progress.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert summary["ok"] is False
    assert summary["researched_this_run"] == 1
    assert summary["uncovered_lines"] == [1]
    assert summary["total_tokens"] == 240
    assert [item["metrics"]["total_tokens"] for item in summary["observation_metrics"]] == [120, 120]
    assert any(event.get("line") == 2 and event["status"] == "researched" for event in progress)


def test_corpus_recovers_feedback_when_later_dispatch_covers_raw(monkeypatch, tmp_path):
    source = tmp_path / "recovered.log"
    source.write_text("alpha\n", encoding="utf-8")
    covered = [{"family_id": "example_family", "revision": 1, "captures": 1}]
    matches = iter([RuntimeError("temporary dispatch failure"), covered])
    monkeypatch.setattr(corpus, "make_agent", lambda: object())

    def dispatch(raw, dispatch="flat"):
        result = next(matches)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(corpus, "matching_parsers", dispatch)
    monkeypatch.setattr(sys, "argv", ["corpus.py", str(source)])

    corpus.main()

    summary = json.loads((tmp_path / "parser-core.summary.json").read_text(encoding="utf-8"))
    feedback_id = summary["failures"][0]["feedback_id"]
    assert summary["ok"] is True
    assert summary["failures"][0]["recovered"] is True
    assert summary["blocking_feedback"] == 0
    assert storage.get_feedback(feedback_id)["feedback"]["status"] == "resolved"


def test_corpus_rejects_open_blocking_feedback(monkeypatch, tmp_path):
    storage.report_feedback(
        source="model",
        agent="parser",
        category="unresolved_parser_issue",
        summary="unsafe parser",
        blocking=True,
    )
    covered = [{"family_id": "one", "revision": 1, "captures": 1}]

    with pytest.raises(RuntimeError, match="open blocking feedback"):
        run_corpus_with_matches(monkeypatch, tmp_path, [covered, covered])


def test_save_grok_resolves_dependencies_from_registry():
    base = storage.save_grok("BASE_WORD", r"[A-Za-z]+", "base word", ["alpha"], ["123"])
    composite = storage.save_grok(
        "WRAPPED_WORD",
        "%{BASE_WORD}(?:-%{BASE_WORD})?",
        "one or two words",
        ["alpha-beta"],
        ["123"],
    )

    assert base["ok"] is True
    assert composite["ok"] is True
    definitions = {item["name"]: item["definition"] for item in storage.list_grok()}
    result = grok.run_grok("%{WRAPPED_WORD:value}", "alpha-beta", definitions)
    assert result["ok"] is True
    assert result["captures"] == {"value": "alpha-beta"}


def test_execute_grok_uses_saved_dependencies():
    storage.save_grok("BASE_WORD", r"[A-Za-z]+", "base word", ["alpha"], ["123"])
    storage.save_grok(
        "WRAPPED_WORD",
        "%{BASE_WORD}(?:-%{BASE_WORD})?",
        "one or two words",
        ["alpha-beta"],
        ["123"],
    )

    result = tools.execute_grok.invoke({
        "pattern": "%{WRAPPED_WORD:value}",
        "input": "alpha-beta",
        "patterns": {},
    })

    assert result["ok"] is True
    assert result["captures"] == {"value": "alpha-beta"}


def test_execute_parser_revision_validates_saved_parser_by_id():
    assert save_response(make_response())["ok"] is True

    result = tools.execute_parser_revision.invoke({
        "family_id": "example_family",
        "revision": 1,
        "raw": "alpha",
    })

    assert result["ok"] is True
    assert result["results"][0]["captures"] == {"value": "alpha"}
    assert tools.execute_parser_revision.invoke({
        "family_id": "example_family",
        "revision": 1,
        "raw": "123",
    })["ok"] is False
    assert tools.execute_parser_revision.invoke({
        "family_id": "missing",
        "revision": 1,
        "raw": "alpha",
    })["error"] == "not_found"


def test_saved_parser_reference_hydrates_exact_parser_and_schema():
    expected = make_response()
    assert save_response(expected)["status"] == "saved"
    referenced = expected.model_copy(update={
        "parser": ParserReference(family_id="example_family", revision=1),
        "record_schema": [],
    })

    resolved, problem = validation.resolve_response_parser(referenced)

    assert problem is None
    assert resolved.parser == expected.parser
    assert resolved.record_schema == expected.record_schema
    assert validation.check_response(resolved, "alpha") is None


def test_saved_parser_reference_rejects_missing_revision():
    referenced = make_response().model_copy(update={
        "parser": ParserReference(family_id="missing", revision=9),
    })

    _, problem = validation.resolve_response_parser(referenced)

    assert problem["error"] == "parser_reference_not_found"


def test_saved_baseline_uses_its_own_schema_not_candidate_schema():
    assert save_response(make_response())["status"] == "saved"
    candidate = make_response(layer_pattern="%{WORD_ALPHA:service}")
    candidate.record_schema[0].name = "service"

    result = tools.evaluate_candidate.invoke({
        "layers": [layer.model_dump(mode="json") for layer in candidate.parser.layers],
        "patterns": {"WORD_ALPHA": r"[A-Za-z]+"},
        "record_schema": [field.model_dump(mode="json") for field in candidate.record_schema],
        "observations": [{"raw": "alpha", "expected": {"service": "alpha"}}],
        "baseline": {"family_id": "example_family", "revision": 1},
    })

    assert result["ok"] is True
    assert result["candidate"]["ok"] is True
    assert result["baseline"]["results"][0]["captures"] == {"value": "alpha"}
    assert result["baseline"]["results"][0]["issues"] == []


def test_semantic_grok_search_limits_results_and_keeps_total(monkeypatch):
    for name in ("ALPHA", "BETA", "GAMMA"):
        assert storage.save_grok(name, r"[A-Za-z]+", "letters", ["alpha"], ["123"])["ok"] is True
    monkeypatch.setattr(semantic, "ensure_embedding", lambda *args: None)
    monkeypatch.setattr(semantic, "model_name", lambda: "fake-embedding")
    monkeypatch.setattr(semantic, "search_embeddings", lambda *args: [
        {"entity_id": "ALPHA", "score": 0.2},
        {"entity_id": "BETA", "score": 0.9},
        {"entity_id": "GAMMA", "score": 0.5},
    ])

    result = semantic.search_grok_semantic("letters", limit=2)

    assert [item["name"] for item in result["patterns"]] == ["BETA", "GAMMA"]
    assert result["total_candidates"] == 3


def test_corpus_records_observation_model_metrics(monkeypatch, tmp_path):
    source = tmp_path / "metrics.log"
    source.write_text("alpha\n", encoding="utf-8")
    covered = [{"family_id": "example_family", "revision": 1, "captures": 1}]
    matches = iter([[], covered])
    monkeypatch.setattr(corpus, "matching_parsers", lambda *args, **kwargs: next(matches))
    monkeypatch.setattr(corpus, "make_agent", lambda: object())

    def fake_observation(agent, raw, model_metrics, **kwargs):
        for key, value in {
            "model_calls": 2,
            "input_tokens": 100,
            "output_tokens": 20,
            "total_tokens": 120,
        }.items():
            model_metrics[key] += value
        return make_response(), 41

    monkeypatch.setattr(corpus, "run_observation", fake_observation)
    monkeypatch.setattr(sys, "argv", ["corpus.py", str(source)])

    corpus.main()

    summary = json.loads((tmp_path / "parser-core.summary.json").read_text(encoding="utf-8"))
    assert summary["observation_metrics"] == [{
        "line": 1,
        "research_id": 41,
        "metrics": {
            "model_calls": 2,
            "input_tokens": 100,
            "output_tokens": 20,
            "total_tokens": 120,
        },
    }]
    progress = (tmp_path / "parser-core.progress.jsonl").read_text(encoding="utf-8")
    assert '"model_metrics": {"model_calls": 2' in progress
