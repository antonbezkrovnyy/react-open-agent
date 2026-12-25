"""Закрытие каталога кодов ошибок (KNOWN_ERROR_CODES в scripts/check_error_codes.py).

Коды ошибок — публичный контракт: они сериализуются в БД и доходят до LLM как
recoverable-подсказки. Здесь те коды, которые больше нигде не произносятся тестом
буквально (`just error-codes` требует буквального литерала): каждый тест триггерит
настоящий эмитент и сверяет строку. Коды со стабильным префиксом и динамическим
суффиксом (`missing_source_path:/путь`) закреплены в своих тестах — test_layers,
test_probe_layers, test_pipeline_codecs, test_tree_matcher.
"""
import json
from pathlib import Path
import re
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

from parser_agent.agent import tools
from parser_agent.domain.models.errors import explain_error
from parser_agent.agent.metrics import make_model_metrics
from parser_agent.domain import (
    CaptureCondition,
    Composite,
    EvidenceCase,
    Literal,
    ParserDefinition,
    ParserResponse,
    PatternLayer,
    SourceRef,
    make_layer,
)
from parser_agent.engine import build_snapshot
from parser_agent.engine.layers import layer_input
from parser_agent.services.runtime import runtime
from parser_agent.services.dream import _assign_research_value
from parser_agent.services.semantic import encode_batch, normalize_vector
from parser_agent.storage.feedback import report_feedback
from parser_agent.storage.localization import upsert_english
from parser_agent.storage.research import update_localization
from scripts.error_coverage import duplicate_catalog_codes, scan_source


def test_literal_value_invariants():
    with pytest.raises(ValueError, match="literal values must be nonempty"):
        Literal(name="ACTION", values=["denied", ""], negative_examples=["allow"])
    with pytest.raises(ValueError, match="literal values must be unique"):
        Literal(name="ACTION", values=["denied", "denied"], negative_examples=["allow"])
    with pytest.raises(ValueError, match="literal values and negative examples must be disjoint"):
        Literal(name="ACTION", values=["denied"], negative_examples=["denied"])


def test_capture_condition_requires_a_test():
    with pytest.raises(ValueError, match="capture condition requires equals, one_of or present"):
        CaptureCondition(field="action")


def test_parser_definition_graph_invariants():
    def parser_with(layers, required_fields=("action",)):
        return ParserDefinition(
            parser_id="test.catalog",
            family="test",
            layers=layers,
            required_fields=list(required_fields),
            evidence=[EvidenceCase(raw="denied", expected={"action": "denied"})],
            negative_evidence=["allowed"],
        )

    with pytest.raises(ValueError, match=re.escape("parser layers require exactly one $raw root")):
        parser_with([
            make_layer(id="first", kind="codec", codec="json"),
            make_layer(id="second", kind="codec", codec="json"),
        ])
    with pytest.raises(ValueError, match=re.escape("parser layers require exactly one $raw root")):
        parser_with([
            make_layer(id="child", source=SourceRef(layer="child", path="/x"), kind="codec", codec="json"),
        ])
    with pytest.raises(ValueError, match="required_fields must be unique"):
        parser_with([make_layer(id="json", kind="codec", codec="json")], ("action", "action"))


def test_probe_codec_closed_to_json():
    with pytest.raises(ValueError, match="probe codec currently supports only json"):
        make_layer(id="probe", kind="codec", codec="cef", mode="probe")


def test_parser_response_decision_contract():
    with pytest.raises(ValueError, match="unknown response must not reference a parser"):
        ParserResponse(decision="unknown", parser_id="test.catalog", reason="verdict")
    with pytest.raises(ValueError, match="accepted response requires parser_id"):
        ParserResponse(decision="reuse", reason="verdict")


INVALID_TREE_PATTERNS = [
    ("invalid_tree_dsl:empty_sequence", "%{ACTION}(?:)"),
    ("invalid_tree_dsl:unclosed_group", "%{ACTION}(?:%{ACTION}"),
    ("invalid_tree_dsl:only_non_capturing_groups", "%{ACTION}(%{ACTION})"),
    ("invalid_tree_dsl:expected_bounded_repetition", "%{ACTION}{2}"),
    ("invalid_tree_dsl:invalid_repetition_range", "%{ACTION}{3,2}"),
    ("invalid_tree_dsl:multiple_quantifiers", "%{ACTION}??"),
]


@pytest.mark.parametrize(("code", "pattern"), INVALID_TREE_PATTERNS)
def test_tree_dsl_rejects_invalid_patterns(code, pattern):
    with pytest.raises(ValueError, match=code):
        build_snapshot(
            literals=[Literal(name="ACTION", values=["denied"], negative_examples=["allow"])],
            composites=[Composite(
                name="INVALID",
                pattern=pattern,
                description="Invalid tree pattern",
                positive_examples=["denied"],
                negative_examples=["allow"],
            )],
        )


def test_layer_input_source_guards():
    # missing_source_layer — ссылка на слой, которого нет в уже выполненных;
    # invalid_source — defense-in-depth: форма слоя проверена моделью, проверка
    # движка страхует собранные в обход модели объекты (model_construct).
    missing = layer_input(make_layer(id="child", source=SourceRef(layer="gone", path="/x"), composite="X"), "raw", {})
    assert missing[0] is None
    assert missing[1].startswith("missing_source_layer")
    bypassed = PatternLayer.model_construct(id="root", source=123, mode="fullmatch", composite="X")
    invalid = layer_input(bypassed, "raw", {})
    assert invalid[0] is None
    assert invalid[1].startswith("invalid_source")


def test_feedback_tool_argument_guards():
    report = tools.feedback.func(action="report")
    assert report["error"] == "category_and_summary_required"
    resolve = tools.feedback.func(action="resolve")
    assert resolve["error"] == "feedback_id_and_resolution_required"


def test_storage_exception_codes_are_declared():
    # поднимается репозиториями/хранилищем как исключение-код (не ответ данных)
    from parser_agent.domain import ERROR_CATALOG

    for code in [
        "draft_version_must_be_zero",
        "active_release_metadata_missing",
        "active_release_missing",
        "draft_insert_lost",
        "feedback_upsert_lost",
        "exchange_upsert_lost",
        "compaction_did_not_converge",
        "embedding_client_unavailable",
        "decoded_input_is_empty",
        "covered dispatch without parser result",
        "Агент не вернул финальное состояние",
        "PARSER_AI_TIMEOUT_SECONDS must be positive",
        "PARSER_DATABASE_URL is required",
        "PARSER_DATABASE_URL must use postgresql+psycopg",
        "semantic_preflight_failed",
        "corpus_acceptance_failed",
        "dream_application_failed",
        "dream_research_not_covered",
        "localization_behavior_changed",
        "localization_not_russian",
        "localization_not_english",
        "localization_too_long",
        "localization_failed",
        "dream_trigger_clock_must_be_aware",
        "dream_trigger_config_positive",
        "exchange_sender_recipient_must_differ",
        "exchange_created_at_must_be_aware",
        "exchange_subject_required",
        "timeout_seconds must be positive",
        "ingestion_empty_raw",
        "ingestion_backpressure",
        "ingestion_invalid_target_mode",
        "ingestion_downgrade_non_native_rows",
        "ingestion_not_found",
        "api_unauthorized",
        "database_not_ready",
        "PARSER_TARGET_MODE is required; choose native or mp",
        "PARSER_TARGET_MODE must be native or mp",
        "PARSER_DREAM_BACKOFF_MIN_SECONDS must not exceed PARSER_DREAM_BACKOFF_MAX_SECONDS",
    ]:
        assert code in ERROR_CATALOG


def test_storage_repository_guards_raise_closed_codes():
    with pytest.raises(ValueError, match="feedback_agent_must_be_parser_or_normalization"):
        report_feedback(None, "категория", "сводка", agent="bogus")
    with pytest.raises(ValueError, match="feedback_target_agent_must_be_parser_or_normalization"):
        report_feedback(None, "категория", "сводка", target_agent="bogus")
    with pytest.raises(ValueError, match="english_description_empty"):
        upsert_english(None, [{"entity_kind": "atom", "entity_id": "A", "field_name": "description", "text_en": "   "}])

    class NoRows:
        def get(self, *args, **kwargs):
            return None

    with pytest.raises(ValueError, match="research_not_found"):
        update_localization(NoRows(), 1, {}, None)


def test_embedding_provider_contract():
    with pytest.raises(ValueError, match="embedding_provider_returned_zero_vector"):
        normalize_vector([0.0, 0.0])
    provider_returns_nothing = SimpleNamespace(
        embeddings=SimpleNamespace(create=lambda **kwargs: SimpleNamespace(data=[])),
    )
    with pytest.raises(ValueError, match="embedding_provider_batch_size_mismatch"):
        encode_batch(provider_returns_nothing, [{"text": "a"}, {"text": "b"}])


def test_apply_compaction_refuses_unequivalent_result(monkeypatch):
    monkeypatch.setattr(runtime, "load_active", lambda: object())
    monkeypatch.setattr(
        runtime,
        "compact_snapshot",
        lambda snapshot: (snapshot, {"changed": True, "equivalence": {"ok": False}}),
    )
    result = runtime.apply_compaction()
    assert result["ok"] is False
    assert result["error"] == "compaction_equivalence_failed"


def test_dream_localization_guards():
    from parser_agent.entrypoints import dream

    class Model:
        def __init__(self, content):
            self.content = content

        def invoke(self, messages):
            return AIMessage(content=self.content)

    metrics = make_model_metrics()
    with pytest.raises(ValueError, match="localization_response_not_object"):
        dream._request_translations(Model("[]"), {"identifier": "English text"}, metrics)
    with pytest.raises(ValueError, match="localization_identifier_mismatch"):
        payload = json.dumps({"translations": {"other": "Русский текст"}}, ensure_ascii=False)
        dream._request_translations(Model(payload), {"identifier": "English text"}, metrics)

    with pytest.raises(ValueError, match="research_localization_root_missing"):
        _assign_research_value({}, None, "report.essence", "Русский текст")


def test_source_emitters_are_catalogued_and_catalog_has_no_duplicates():
    from parser_agent.domain import ERROR_CATALOG

    source = Path(__file__).resolve().parents[1] / "src" / "parser_agent"
    missing = [item for item in scan_source(source, ERROR_CATALOG) if item.code is None]
    assert missing == []
    errors_path = source / "domain" / "models" / "errors.py"
    assert duplicate_catalog_codes(errors_path) == []


def test_emitter_scan_detects_missing_and_dynamic_codes(tmp_path):
    from parser_agent.domain import ERROR_CATALOG

    source = tmp_path / "sample.py"
    source.write_text(
        "def f(name):\n"
        "    raise ValueError('uncatalogued_test_code')\n"
        "def g(name):\n"
        "    raise ValueError(f'capture_collision:{name}')\n",
        encoding="utf-8",
    )
    emissions = scan_source(tmp_path, ERROR_CATALOG)
    missing = [item for item in emissions if item.code is None]
    assert [item.literal for item in missing] == ["uncatalogued_test_code"]
    dynamic = next(item for item in emissions if item.code == "capture_collision")
    assert dynamic.dynamic is True and dynamic.llm is True


def test_exchange_resolution_codes_have_recovery():
    assert explain_error("exchange_request_id_required").recovery
    assert explain_error("exchange_resolution_required").recovery
