from parser_registry.services.dream import DreamProposal, DreamRequest, consolidation_report, run_dream
from parser_registry.domain import Atom, Composite, FieldSpec, Literal, ParserDefinition, RegistrySnapshot, make_layer


def parser(parser_id: str, field_type: str) -> ParserDefinition:
    return ParserDefinition(
        parser_id=parser_id,
        family="custom",
        layers=[make_layer(id="root", composite="ROOT")],
        required_fields=["result"],
        record_schema=[FieldSpec(name="result", source="$.result", type=field_type)],
        evidence=[{"raw": "ok", "expected": {"result": "ok"}}],
        negative_evidence=["no"],
        description="Тестовый parser",
    )


def test_dream_report_finds_reduction_and_actualization_candidates():
    snapshot = RegistrySnapshot(
        version=7,
        family_descriptions={"custom": "Custom events"},
        literals=[
            Literal(name="SP", values=[" "], negative_examples=["_"], description="Space"),
            Literal(name="SPACE", values=[" "], negative_examples=["_"], description="Space alias"),
        ],
        atoms=[Atom(name="UNUSED", pattern="x", positive_examples=["x"], negative_examples=["y"])],
        composites=[Composite(name="ROOT", pattern="%{SP}", dependencies={"SP": "hash"}, positive_examples=[" "], negative_examples=["x"], description="Root")],
        parsers=[parser("custom.one", "string"), parser("custom.two", "integer")],
    )
    report = consolidation_report(snapshot)
    assert report["release"] == 7
    assert report["read_only"] is True
    assert report["can_apply"] is False
    by_kind = {}
    for candidate in report["candidates"]:
        by_kind.setdefault(candidate["kind"], []).append(candidate)
    duplicate = by_kind["duplicate_components"][0]
    assert duplicate["entities"] == ["SP", "SPACE"]
    assert duplicate["references"]["SP"] == {"parsers": ["custom.one", "custom.two"], "composites": ["ROOT"]}
    assert duplicate["references"]["SPACE"] == {"parsers": [], "composites": []}
    assert [candidate["entities"] for candidate in by_kind["unused_component"]] == [["SPACE"], ["UNUSED"]]
    assert by_kind["missing_description"][0]["entities"] == ["UNUSED"]
    assert by_kind["field_type_conflict"][0]["entities"] == ["result"]
    assert by_kind["localization"][0]["kind"] == "localization"
    assert report["summary"]["english_descriptions"] == 4
    assert report["summary"]["candidates"] == 6


def test_dream_report_accepts_clean_snapshot():
    snapshot = RegistrySnapshot(
        version=2,
        family_descriptions={"custom": "Пользовательские события"},
        literals=[Literal(name="SP", values=[" "], negative_examples=["_"], description="Пробел")],
        composites=[Composite(name="ROOT", pattern="%{SP}", dependencies={"SP": "hash"}, positive_examples=[" "], negative_examples=["x"], description="Корень")],
        parsers=[parser("custom.one", "string")],
    )
    report = consolidation_report(snapshot)
    assert report["candidates"] == []
    assert report["summary"]["candidates"] == 0


def clean_snapshot() -> RegistrySnapshot:
    return RegistrySnapshot(
        version=2,
        family_descriptions={"custom": "Пользовательские события"},
        literals=[Literal(name="SP", values=[" "], negative_examples=["_"], description="Пробел")],
        composites=[Composite(name="ROOT", pattern="%{SP}", dependencies={"SP": "hash"}, positive_examples=[" "], negative_examples=["x"], description="Корень")],
        parsers=[parser("custom.one", "string")],
    )


def test_run_dream_merges_normalization_proposal():
    proposal = DreamProposal(
        source="normalization",
        kind="extraction_requirement",
        title="Нормализатору нужно новое поле",
        entities=["custom.one", "src_port"],
        reason="Нормализатор не может получить src_port из captures.",
        action="Расширить record_schema парсера custom.one.",
        parser_ids=["custom.one"],
        requirement_id="req-42",
        references={"custom.one": {"parsers": ["custom.one"], "composites": []}},
    )
    report = run_dream(
        clean_snapshot(),
        DreamRequest(trigger="normalization", requested_by="normalizer", note="from normalization dream", proposals=[proposal]),
    )
    assert report["trigger"] == "normalization"
    assert report["requested_by"] == "normalizer"
    assert report["request_note"] == "from normalization dream"
    assert report["read_only"] is True
    assert report["can_apply"] is False
    assert report["summary"]["proposals"] == 1
    assert report["summary"]["normalization_proposals"] == 1
    assert report["proposal_ids"] == ["req-42"]
    external = [item for item in report["candidates"] if item["origin"] == "normalization"]
    assert [item["candidate_id"] for item in external] == ["DREAM-001"]
    assert external[0]["kind"] == "extraction_requirement"
    assert external[0]["parser_ids"] == ["custom.one"]


def test_run_dream_defaults_to_manual_trigger():
    report = run_dream(clean_snapshot())
    assert report["trigger"] == "manual"
    assert report["requested_by"] == ""
    assert report["summary"]["proposals"] == 0
    assert report["summary"]["normalization_proposals"] == 0
    assert report["proposal_ids"] == []
