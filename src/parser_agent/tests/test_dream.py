import json

import pytest
from langchain_core.messages import AIMessage

from parser_agent.services.dream import DreamProposal, DreamRequest, run_dream
from parser_agent.domain import (
    Atom,
    Composite,
    EvidenceCase,
    FieldSpec,
    Literal,
    ParserDefinition,
    ParserResponse,
    FormatFeature,
    Pitfall,
    RegistrySnapshot,
    ResearchReport,
    StructureNode,
    Uncertainty,
    make_layer,
)
from parser_agent.engine import build_snapshot, compact_snapshot, execute_parser, validate_snapshot


class FakeLocalizationModel:
    def __init__(self, russian=True, raw=False, preserve=False):
        self.russian = russian
        self.raw = raw
        self.preserve = preserve
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        targets = json.loads(messages[-1].content)
        english = any(
            isinstance(message.content, str) and message.content.startswith("Translate Parser Registry")
            for message in messages[:-1]
        )
        translations = {
            identifier: (
                targets[identifier] if self.preserve
                else f"English description {identifier}" if english or not self.russian
                else f"Русское описание {identifier}"
            )
            for identifier in targets
        }
        payload = translations if self.raw else {"translations": translations}
        return AIMessage(
            content=json.dumps(payload, ensure_ascii=False),
            usage_metadata={"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
        )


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
    report = run_dream(snapshot)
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
    report = run_dream(snapshot)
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


def compactable_snapshot() -> RegistrySnapshot:
    parser = ParserDefinition(
        parser_id="test.compaction",
        family="test",
        layers=[make_layer(id="root", composite="ROOT")],
        required_fields=["left", "right"],
        record_schema=[
            FieldSpec(name="left", source="$.left", description="Left value"),
            FieldSpec(name="right", source="$.right", description="Right value"),
        ],
        evidence=[
            EvidenceCase(raw="denied allowed", expected={"left": "denied", "right": "allowed"}),
            EvidenceCase(raw="allowed denied", expected={"left": "allowed", "right": "denied"}),
        ],
        negative_evidence=["denied", "unknown unknown"],
        description="Compaction regression parser",
    )
    return build_snapshot(
        literals=[
            Literal(name="LEFT_SPACE", values=[" "], negative_examples=["_"], description="Left separator"),
            Literal(name="RIGHT_SPACE", values=[" "], negative_examples=["_"], description="Right separator"),
            Literal(name="UNUSED_LITERAL", values=["x"], negative_examples=["y"], description="Unused literal"),
        ],
        atoms=[
            Atom(name="LEFT_VALUE", pattern="(?:denied|allowed)", positive_examples=["denied", "allowed"],
                 negative_examples=["unknown"], description="Left value"),
            Atom(name="RIGHT_VALUE", pattern="(?:denied|allowed)", positive_examples=["allowed", "denied"],
                 negative_examples=["unknown"], description="Right value"),
            Atom(name="UNUSED_ATOM", pattern="x", positive_examples=["x"], negative_examples=["y"],
                 description="Unused atom"),
        ],
        composites=[
            Composite(name="LEFT_CAPTURE", pattern="%{LEFT_VALUE}",
                      positive_examples=["denied", "allowed"], negative_examples=["unknown"], description="Left capture"),
            Composite(name="RIGHT_CAPTURE", pattern="%{RIGHT_VALUE}",
                      positive_examples=["allowed", "denied"], negative_examples=["unknown"], description="Right capture"),
            Composite(
                name="ROOT",
                pattern="%{LEFT_CAPTURE:left}%{LEFT_SPACE}%{RIGHT_CAPTURE:right}%{RIGHT_SPACE}?",
                positive_examples=["denied allowed", "allowed denied"],
                negative_examples=["denied", "unknown unknown"],
                description="Root captures",
            ),
            Composite(name="UNUSED_COMPOSITE", pattern="%{UNUSED_ATOM}",
                      positive_examples=["x"], negative_examples=["y"], description="Unused composite"),
        ],
        parsers=[parser],
        family_descriptions={"test": "Compaction tests"},
    )


def publishable_compactable_snapshot() -> RegistrySnapshot:
    snapshot = compactable_snapshot()
    return snapshot.model_copy(update={
        "literals": [item for item in snapshot.literals if item.name != "UNUSED_LITERAL"],
        "atoms": [item for item in snapshot.atoms if item.name != "UNUSED_ATOM"],
        "composites": [item for item in snapshot.composites if item.name != "UNUSED_COMPOSITE"],
    })


def test_compaction_merges_transitive_duplicates_and_removes_unreachable():
    snapshot = compactable_snapshot()
    parser = snapshot.parsers[0]
    before = [execute_parser(snapshot, parser, case.raw) for case in parser.evidence]

    compacted, report = compact_snapshot(snapshot)

    assert report["status"] == "compacted"
    assert report["changed"] is True
    assert report["equivalence"]["ok"] is True
    assert report["before"] == {"literals": 3, "atoms": 3, "composites": 4, "parsers": 1}
    assert report["after"] == {"literals": 1, "atoms": 1, "composites": 2, "parsers": 1}
    assert {item["kind"] for item in report["merged"]} == {"literal", "atom", "composite"}
    assert {item["kind"] for item in report["removed"]} == {"literal", "atom", "composite"}
    root = next(item for item in compacted.composites if item.name == "ROOT")
    assert root.pattern == "%{LEFT_CAPTURE:left}%{LEFT_SPACE}%{LEFT_CAPTURE:right}%{LEFT_SPACE}?"
    literal = next(item for item in compacted.literals if item.name == "LEFT_SPACE")
    assert literal.description.splitlines() == ["Left separator", "Right separator"]
    assert [execute_parser(compacted, compacted.parsers[0], case.raw) for case in parser.evidence] == before
    assert validate_snapshot(compacted)["ok"] is True

    unchanged, second = compact_snapshot(compacted)
    assert second["status"] == "unchanged"
    assert unchanged.content_hash() == compacted.content_hash()


def test_compaction_does_not_merge_permuted_literal_alternatives():
    snapshot = publishable_compactable_snapshot()
    literals = []
    for item in snapshot.literals:
        if item.name == "LEFT_SPACE":
            item = item.model_copy(update={"values": [" ", "\t"]})
        elif item.name == "RIGHT_SPACE":
            item = item.model_copy(update={"values": ["\t", " "]})
        literals.append(item)
    snapshot = snapshot.model_copy(update={"literals": literals})

    compacted, report = compact_snapshot(snapshot)

    assert report["equivalence"]["ok"] is True
    assert {item.name for item in compacted.literals} == {"LEFT_SPACE", "RIGHT_SPACE"}


def test_capture_mutation_is_a_review_candidate_not_an_automatic_change():
    snapshot = build_snapshot(
        literals=[
            Literal(name="LEFT_ACTION", values=["denied"], negative_examples=["allowed"], description="Left action"),
            Literal(name="RIGHT_ACTION", values=["allowed"], negative_examples=["denied"], description="Right action"),
            Literal(name="LEFT_PREFIX", values=["left"], negative_examples=["right"], description="Left context word"),
            Literal(name="RIGHT_PREFIX", values=["right"], negative_examples=["left"], description="Right context word"),
            Literal(name="SP", values=[" "], negative_examples=["_"], description="Space"),
        ],
        composites=[Composite(
            name="ROOT",
            pattern="%{LEFT_PREFIX}%{SP}%{LEFT_ACTION:action}|%{RIGHT_PREFIX}%{SP}%{RIGHT_ACTION:action}",
            positive_examples=["left denied", "right allowed"],
            negative_examples=["left allowed"],
            description="Contextual action",
        )],
        parsers=[ParserDefinition(
            parser_id="test.capture_probe",
            family="test",
            layers=[make_layer(id="root", composite="ROOT")],
            required_fields=["action"],
            record_schema=[FieldSpec(name="action", source="$.action", description="Observed action")],
            evidence=[
                EvidenceCase(raw="left denied", expected={"action": "denied"}),
                EvidenceCase(raw="right allowed", expected={"action": "allowed"}),
            ],
            negative_evidence=["left allowed"],
            description="Capture probe parser",
        )],
        family_descriptions={"test": "Capture probe tests"},
    )

    report = run_dream(snapshot)

    candidates = [item for item in report["candidates"] if item["kind"] == "capture_mutation"]
    assert candidates
    assert candidates[0]["references"]["mutated_raw"] == "left allowed"
    assert report["read_only"] is True
    assert report["can_apply"] is False


def test_dream_recovery_report_separates_covered_and_unknown():
    snapshot = compactable_snapshot()
    covered = snapshot.parsers[0].evidence[0].raw

    report = run_dream(snapshot, raws=[covered, covered, "totally unrelated"])

    assert report["summary"]["recovery_observations"] == 3
    assert report["summary"]["recovery_covered"] == 2
    assert report["summary"]["recovery_unknown"] == 1
    recovery = [item for item in report["candidates"] if item["origin"] == "recovery"]
    assert len(recovery) == 1
    assert recovery[0]["references"]["raw"] == "totally unrelated"


def test_apply_compaction_publishes_equivalent_release(postgres_registry):
    snapshot = publishable_compactable_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["version"] == 1
    before = postgres_registry.load_active()
    raw = before.parsers[0].evidence[0].raw
    expected = execute_parser(before, before.parsers[0], raw)["captures"]

    applied = postgres_registry.apply_compaction()

    assert applied["ok"] is True
    assert applied["version"] == 2
    after = postgres_registry.load_active()
    assert (len(after.literals), len(after.atoms), len(after.composites)) == (1, 1, 2)
    assert execute_parser(after, after.parsers[0], raw)["captures"] == expected
    unchanged = postgres_registry.apply_compaction()
    assert unchanged["status"] == "unchanged"
    assert unchanged["version"] == 2


def test_extraction_requirement_uses_exchange_payload_without_reverse_storage_import():
    import inspect
    from parser_agent.entrypoints import dream as dream_entrypoint

    payload = {
        "requirement_id": "requirement-1",
        "parser_id": "test.auth",
        "field": "tail",
        "expected_contract": {"type": "string", "nullable": True},
        "golden_tests": [{"raw": "left right extra", "expected": {"tail": "extra"}}],
        "evidence": {"sample_rows": ["left right extra"], "coverage": 1.0},
    }
    requirement, error = dream_entrypoint._load_extraction_requirement({"details": {"requirement": payload}})
    assert error is None and requirement is not None
    assert requirement.requirement_id == "requirement-1"
    assert requirement.golden_tests[0].expected == {"tail": "extra"}

    legacy, legacy_error = dream_entrypoint._load_extraction_requirement({"details": {"requirement_id": "legacy-only"}})
    assert legacy is None and legacy_error == "typed_requirement_not_found"
    malformed, malformed_error = dream_entrypoint._load_extraction_requirement({"details": {"requirement": {"parser_id": "test.auth"}}})
    assert malformed is None and malformed_error == "typed_requirement_invalid"
    assert "normalization_agent.storage" not in inspect.getsource(dream_entrypoint)


def test_apply_dream_recovers_first_and_researches_only_remaining_unknown(postgres_registry, monkeypatch):
    pytest.importorskip("normalization_agent")
    from normalization_agent.domain.models.requirements import ExtractionRequirement
    from normalization_agent.services.extraction import propose_requirement
    from parser_agent.services.exchange import normalization_to_parser

    snapshot = publishable_compactable_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["version"] == 1
    active = postgres_registry.load_active()
    parser = active.parsers[0]
    raw = "allowed\tdenied extra"
    proposed = propose_requirement(active, ExtractionRequirement(
        family_id=parser.family,
        parser_id=parser.parser_id,
        field="tail",
        expected_contract={"type": "string", "nullable": True},
        evidence={"sample_rows": [raw], "coverage": 1.0},
        golden_tests=[{"raw": raw, "expected": {"tail": "extra"}}],
        impact={"blocked_records": 1, "family_volume": 1, "consumer": "test.consumer", "priority": "normal"},
        base_parser_release=active.version,
    ))
    assert proposed["ok"] is True, proposed
    requirement_id = proposed["requirement"]["requirement_id"]
    normalization_to_parser(
        "extraction_requirement",
        parser.parser_id,
        "Нужен новый capture tail на новой RAW",
        [raw],
        "Извлечь tail как string и пройти golden tests",
        details={"requirement_id": requirement_id, "requirement": proposed["requirement"]},
    )
    normalization_to_parser(
        "uncovered_raw",
        parser.parser_id,
        "Previous missing RAW",
        ["denied allowed"],
        "Добавить парсер для denied allowed",
        blocking=True,
    )
    normalization_to_parser(
        "normalization_review",
        parser.parser_id,
        "Unrelated normalization review",
        ["denied allowed"],
        "Проверить контракт",
    )
    calls = []

    def fake_research(agent, raw, **kwargs):
        calls.append(raw)
        assert "extraction_requirement" in kwargs["guidance"]
        assert '"field": "tail"' in kwargs["guidance"]
        active = postgres_registry.load_active()
        literal = active.literals[0].model_copy(update={"values": [" ", "\t"]})
        parser = active.parsers[0]
        root = next(item for item in active.composites if item.name == "ROOT")
        root = root.model_copy(update={
            "pattern": (
                "%{LEFT_CAPTURE:left}%{LEFT_SPACE}%{RIGHT_CAPTURE:right}%{RIGHT_SPACE}?"
                "(?:%{RIGHT_SPACE}%{EXTRA_CAPTURE:tail})?"
            ),
            "positive_examples": [*root.positive_examples, raw],
        })
        updated = parser.model_copy(update={
            "evidence": [*parser.evidence, EvidenceCase(
                raw=raw,
                expected={"left": "allowed", "right": "denied", "tail": "extra"},
            )],
            "record_schema": [*parser.record_schema, FieldSpec(
                name="tail",
                source="$.tail",
                required=False,
                description="Optional trailing value",
            )],
        })
        extra_atom = Atom(
            name="EXTRA_VALUE",
            pattern="[a-z]+",
            positive_examples=["extra"],
            negative_examples=["123"],
            description="Trailing value",
        )
        extra_composite = Composite(
            name="EXTRA_CAPTURE",
            pattern="%{EXTRA_VALUE}",
            positive_examples=["extra"],
            negative_examples=["123"],
            description="Trailing capture",
        )
        candidate = build_snapshot(
            active,
            literals=[literal],
            atoms=[extra_atom],
            composites=[root, extra_composite],
            parsers=[updated],
        )
        draft = postgres_registry.save_draft(candidate)
        published = postgres_registry.publish_draft(draft["draft_id"])
        assert published["ok"] is True
        return ParserResponse(
            decision="reuse",
            parser_id=parser.parser_id,
            log_description="Observed capture format",
            reason="Dream recovery",
        ), 1

    from parser_agent.entrypoints import dream as dream_entrypoint

    monkeypatch.setattr(dream_entrypoint, "run_observation", fake_research)
    localization_model = FakeLocalizationModel()
    report = dream_entrypoint.apply_dream(
        DreamRequest(),
        ["denied allowed", "denied allowed"],
        agent=object(),
        localization_model=localization_model,
    )

    assert report["application"]["ok"] is True
    assert report["application"]["recovery"]["covered_without_model"] == 3
    assert report["application"]["recovery"]["researched"] == []
    extraction = report["application"]["feedback"]["extraction"]
    assert extraction["ok"] is True
    assert len(extraction["items"][0]["research"]) == 1
    assert extraction["items"][0]["status"] == "resolved"
    assert calls == [raw]
    assert report["application"]["verification"]["covered"] == 4
    assert report["application"]["localization"]["model_calls"] == 1
    assert report["application"]["draft_cleanup"]["deleted"]
    assert postgres_registry.get_draft(saved["draft_id"]) is None
    messages = postgres_registry.list_exchange_messages(status=None)
    previous = next(item for item in messages if item["payload"].get("category") == "uncovered_raw")
    extraction_feedback = next(item for item in messages if item["payload"].get("category") == "extraction_requirement")
    unrelated = next(item for item in messages if item["payload"].get("category") == "normalization_review")
    assert previous["status"] == "resolved"
    assert extraction_feedback["status"] == "resolved"
    assert unrelated["status"] == "open"


def test_apply_dream_keeps_mail_open_when_gate_fails(postgres_registry, monkeypatch):
    pytest.importorskip("normalization_agent")
    snapshot = publishable_compactable_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["version"] == 1
    active = postgres_registry.load_active()
    covered_raw = active.parsers[0].evidence[0].raw
    from parser_agent.services.exchange import normalization_to_parser
    normalization_to_parser(
        "uncovered_raw",
        active.parsers[0].parser_id,
        "Covered already RAW",
        [covered_raw],
        "Добавить парсер для covered_raw",
        blocking=True,
    )

    from parser_agent.entrypoints import dream as dream_entrypoint
    from parser_agent.services import runtime as parser_runtime

    monkeypatch.setattr(
        parser_runtime, "apply_compaction", lambda: {"ok": False, "error": "compaction_equivalence_failed"}
    )
    report = dream_entrypoint.apply_dream(
        DreamRequest(), [], localization_model=FakeLocalizationModel()
    )

    assert report["application"]["ok"] is False
    assert report["application"]["feedback"]["resolved_recovery"] == []
    assert report["application"]["verification"]["ok"] is True
    item = next(
        message for message in postgres_registry.list_exchange_messages(status=None)
        if message["payload"].get("category") == "uncovered_raw"
    )
    assert item["status"] == "open"


def test_apply_dream_resolves_parser_feedback_after_green_gates(postgres_registry):
    snapshot = publishable_compactable_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["ok"] is True
    raw = postgres_registry.load_active().parsers[0].evidence[0].raw
    reported = postgres_registry.report_feedback(
        "research_failed", "previous observation failed", [raw], blocking=True,
    )

    from parser_agent.entrypoints import dream as dream_entrypoint

    report = dream_entrypoint.apply_dream(DreamRequest(), [], localization_model=FakeLocalizationModel())
    assert report["application"]["ok"] is True
    assert report["application"]["feedback"]["resolved_parser_feedback"] == [f"feedback:{reported['id']}"]
    assert postgres_registry.list_feedback("open", agent="parser") == []


def test_draft_cleanup_deletes_only_published_with_persisted_release(postgres_registry):
    snapshot = publishable_compactable_snapshot()
    published_draft = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(published_draft["draft_id"])["version"] == 1
    active = postgres_registry.load_active()
    unfinished = postgres_registry.save_draft(build_snapshot(
        active,
        family_descriptions={"test": "Unfinished draft work"},
    ))

    cleaned = postgres_registry.cleanup_drafts()

    assert cleaned["ok"] is True
    assert [item["draft_id"] for item in cleaned["deleted"]] == [published_draft["draft_id"]]
    assert postgres_registry.get_draft(published_draft["draft_id"]) is None
    assert postgres_registry.get_draft(unfinished["draft_id"])["status"] == "draft"
    assert postgres_registry.load_active().version == 1
    assert postgres_registry.cleanup_drafts()["deleted"] == []


def test_localization_changes_only_descriptions_and_is_idempotent(postgres_registry):
    snapshot = publishable_compactable_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["version"] == 1
    before = postgres_registry.load_active()
    raw = before.parsers[0].evidence[0].raw
    expected = execute_parser(before, before.parsers[0], raw)["captures"]
    model = FakeLocalizationModel()

    from parser_agent.entrypoints import dream as dream_entrypoint

    localized = dream_entrypoint.apply_localization(model)

    assert localized["ok"] is True
    assert localized["version"] == 2
    assert localized["model_calls"] == 1
    assert localized["total_tokens"] == 150
    after = postgres_registry.load_active()
    assert after.parsers[0].description.startswith("Русское описание")
    assert after.family_descriptions["test"].startswith("Русское описание")
    assert after.composites[-1].pattern == before.composites[-1].pattern
    assert execute_parser(after, after.parsers[0], raw)["captures"] == expected
    unchanged = dream_entrypoint.apply_localization(model)
    assert "status" in unchanged, unchanged
    assert unchanged["status"] == "unchanged"
    assert unchanged["version"] == 2
    assert model.calls == 1


def test_invalid_localization_does_not_publish(postgres_registry):
    snapshot = publishable_compactable_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["version"] == 1

    from parser_agent.entrypoints import dream as dream_entrypoint

    result = dream_entrypoint.apply_localization(FakeLocalizationModel(russian=False))

    assert result["ok"] is False
    assert "localization_not_russian" in result["error"]
    assert postgres_registry.load_active().version == 1


def test_localization_restores_missing_english_for_model(postgres_registry):
    snapshot = publishable_compactable_snapshot().model_copy(update={
        "literals": [item.model_copy(update={"description": "Русское описание"}) for item in publishable_compactable_snapshot().literals],
        "atoms": [item.model_copy(update={"description": "Русское описание"}) for item in publishable_compactable_snapshot().atoms],
        "composites": [item.model_copy(update={"description": "Русское описание"}) for item in publishable_compactable_snapshot().composites],
        "parsers": [item.model_copy(update={"description": "Русское описание"}) for item in publishable_compactable_snapshot().parsers],
        "family_descriptions": {"test": "Русское описание"},
    })
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["version"] == 1
    model = FakeLocalizationModel()

    from parser_agent.entrypoints import dream as dream_entrypoint
    from parser_agent.services.semantic import documents

    localized = dream_entrypoint.apply_localization(model)

    assert localized["ok"] is True
    assert localized["status"] == "unchanged"
    assert localized["version"] == 1
    assert localized["model_calls"] == 1
    assert localized["english_descriptions"] > 0
    english = postgres_registry.english_descriptions()
    assert english
    assert all("Русское описание" not in value for value in english.values())
    assert any(value.startswith("English description") for value in english.values())
    indexed = documents(postgres_registry.load_active(), english_texts=english)
    assert any("Description: English description" in item["text"] for item in indexed)
    unchanged = dream_entrypoint.apply_localization(model)
    assert unchanged["status"] == "unchanged"
    assert model.calls == 1


def test_research_is_translated_into_russian_without_changing_original(postgres_registry):
    snapshot = publishable_compactable_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["version"] == 1
    parser = postgres_registry.load_active().parsers[0]
    response = ParserResponse(
        decision="extend",
        parser_id=parser.parser_id,
        log_description="Observed ACL log",
        reason="New grammar branch",
        research_report=ResearchReport(
            essence="Observed ACL action",
            structure=[StructureNode(
                path="$.action",
                format="Action token",
                transform="Extract literal",
                confidence="observed",
            )],
            strategy=["Match action token"],
            record_schema=[FieldSpec(name="action", source="$.action", description="ACL action")],
            format_features=[FormatFeature(
                property="Case sensitivity",
                implication="Values are lowercase",
                confidence="observed",
            )],
            pitfalls=[Pitfall(
                name="Wrong delimiter",
                mechanism="Parser rejects row",
                remediation="Check colon",
            )],
            uncertainties=[Uncertainty(
                claim="Vendor is inferred",
                confidence="inferred",
                required_context="Vendor documentation",
            )],
        ),
    )
    research_id = postgres_registry.save_research(response)["id"]
    model = FakeLocalizationModel()

    from parser_agent.entrypoints import dream as dream_entrypoint
    from parser_agent.services import runtime as parser_runtime

    localized = dream_entrypoint.apply_localization(model)

    assert localized["ok"] is True
    assert localized["research"]["records"] == 1
    assert localized["research"]["text_fields"] > 5
    original = postgres_registry.get_research(research_id)
    assert original["response"].log_description == "Observed ACL log"
    assert original["report"].essence == "Observed ACL action"
    assert original["response_ru"]["log_description"].startswith("Русское описание")
    assert original["response_ru"]["reason"].startswith("Русское описание")
    assert original["report_ru"]["essence"].startswith("Русское описание")
    assert original["report_ru"]["strategy"][0].startswith("Русское описание")
    assert original["report_ru"]["structure"][0]["format"] == "Action token"
    assert original["report_ru"]["structure"][0]["transform"] == "Extract literal"
    assert original["report_ru"]["record_schema"][0]["description"].startswith("Русское описание")
    assert original["report_ru"]["format_features"][0]["property"].startswith("Русское описание")
    assert original["report_ru"]["pitfalls"][0]["mechanism"].startswith("Русское описание")
    assert original["report_ru"]["uncertainties"][0]["required_context"].startswith("Русское описание")
    detail = parser_runtime.get_research(research_id)
    assert detail["response_ru"] == original["response_ru"]
    assert detail["report_ru"] == original["report_ru"]
    unchanged = dream_entrypoint.apply_localization(model)
    assert unchanged["research"]["status"] == "unchanged"
    assert unchanged["research"]["records"] == 0


def test_localization_accepts_unwrapped_model_response(postgres_registry):
    snapshot = publishable_compactable_snapshot()
    saved = postgres_registry.save_draft(snapshot)
    assert postgres_registry.publish_draft(saved["draft_id"])["version"] == 1

    from parser_agent.entrypoints import dream as dream_entrypoint

    result = dream_entrypoint.apply_localization(FakeLocalizationModel(raw=True))

    assert result["ok"] is True
    assert result["translated"]


def test_localization_preserves_technical_identifiers():
    from types import SimpleNamespace
    from parser_agent.agent.metrics import make_model_metrics
    from parser_agent.entrypoints.dream import _request_translations
    from parser_agent.services.dream import research_localization_targets

    targets = {"research:1:report.pitfalls.0.name": "resource_limit:max_parse_steps"}
    translated = _request_translations(FakeLocalizationModel(preserve=True), targets, make_model_metrics())
    assert translated == targets

    record = SimpleNamespace(
        id=1,
        response={},
        report={"structure": [{"path": "$.action", "format": "denied | permitted | est-allowed"}]},
        response_ru=None,
        report_ru=None,
    )
    assert research_localization_targets([record]) == {}
