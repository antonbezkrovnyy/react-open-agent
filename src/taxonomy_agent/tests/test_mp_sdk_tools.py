import json
from pathlib import Path
from types import SimpleNamespace

import pytest
pytest.importorskip("mp_siem_sdk")

from taxonomy_agent.agent import mp_tools, tools
from taxonomy_agent.agent.session import TaxonomySession
from mp_siem_sdk import MpEvidenceCase, MpReferenceSearch, MpSiemSdk, MpSiemSdkConfig, MpValidationReport


pytestmark = pytest.mark.mp


def _write_reference_page(root: Path, content: bytes) -> None:
    relative = "pages/doc.md"
    page = root / relative
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_bytes(content)
    manifest = {
        "documents": [{
            "id": "doc",
            "title": "Document",
            "url": "https://example/doc",
            "markdown": relative,
            "section_path": ["Reference"],
            "content_sha256": "",
            "content_bytes": len(content),
            "ok": True,
        }],
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def test_mp_tools_validate_formula_and_search_official_reference(monkeypatch, taxonomy, observation, taxonomy_service):
    class FakeSdk:
        def validate(self, formula, evidence, config):
            assert formula.startswith("TEXT =")
            assert len(evidence) == 1
            assert config == {"sdk": "test"}
            return MpValidationReport(ok=True, graph_ok=True, replay_ok=True)

    monkeypatch.setattr(mp_tools, "get_mp_siem_sdk", lambda: FakeSdk())
    monkeypatch.setattr(mp_tools, "config_from_env", lambda: {"sdk": "test"})
    session = TaxonomySession("task", observation.raw_evidence, observation, taxonomy, run_id="test", case_id="case")
    native_registry = {item.name: item for item in tools.build_tools(session, taxonomy_service)}
    assert {"search_mp_siem_reference", "get_mp_siem_reference_page", "validate_mp_formula"}.isdisjoint(native_registry)
    assert {"mp_formula", "coordinated_event"}.isdisjoint(native_registry["set_case"].args)
    assert "mp_formula" not in native_registry["set_case"].description
    assert "mp_formula" not in native_registry["upsert_mapping"].description
    assert native_registry["submit"].return_direct is True
    rejected = native_registry["set_case"].invoke({"case_id": "case", "mp_formula": "TEXT = 'x'"})
    assert rejected["error"] == "invalid_tool_arguments"
    registry = {item.name: item for item in tools.build_tools(session, taxonomy_service, target_mode="mp")}
    report = registry["validate_mp_formula"].invoke({
        "formula": "TEXT = 'example'",
        "evidence": [MpEvidenceCase(case_id="one", raw="raw-one")],
    })
    assert report["ok"] and report["graph_ok"] and report["replay_ok"]

    names = set(registry)
    assert "search_mp_siem_reference" in names
    assert "get_mp_siem_reference_page" in names
    assert "validate_mp_formula" in names
    assert {
        "mp_reference_page_not_found",
        "mp_reference_invalid_offset",
        "mp_reference_invalid_manifest",
        "mp_reference_document_unavailable",
        "mp_reference_document_too_large",
        "mp_reference_document_changed",
        "mp_reference_document_invalid",
        "mp_reference_invalid_page",
        "mp_reference_config_invalid",
        "mp_sdk_filesystem_failed",
        "embedding_provider_batch_size_mismatch",
        "embedding_provider_count_mismatch",
        "embedding_provider_dimension_mismatch",
        "embedding_provider_invalid_vector",
        "embedding_provider_returned_zero_vector",
    } <= set(tools.ERROR_CATALOG)
    assert tools.TOOL_ERROR_CODES == frozenset(tools.ERROR_CATALOG)

    monkeypatch.setenv("MP_SIEM_DOCS_DIR", r"C:\Users\aa.bezkrovnyy\Downloads\test_agent\docs\mp_siem_28.0")
    found = registry["search_mp_siem_reference"].invoke({"query": "csv", "limit": 10})
    assert found["ok"] and any(item["title"] == "csv" for item in found["items"])


def test_failed_formula_cannot_be_replayed_with_unchanged_evidence(monkeypatch, taxonomy, observation, taxonomy_service):
    calls = []

    class FakeSdk:
        def validate(self, formula, evidence, config):
            calls.append((formula, evidence))
            return MpValidationReport(ok=False, graph_ok=True, replay_ok=False, errors=["mp_sdk_expected_normalized"])

    monkeypatch.setattr(mp_tools, "get_mp_siem_sdk", lambda: FakeSdk())
    monkeypatch.setattr(mp_tools, "config_from_env", lambda: {"sdk": "test"})
    session = TaxonomySession("task", observation.raw_evidence, observation, taxonomy, run_id="test", case_id="case")
    registry = {item.name: item for item in tools.build_tools(session, taxonomy_service, target_mode="mp")}
    arguments = {
        "formula": "TEXT = 'broken'",
        "evidence": [MpEvidenceCase(case_id="one", raw="raw-one")],
    }
    first = registry["validate_mp_formula"].invoke(arguments)
    repeated = registry["validate_mp_formula"].invoke(arguments)
    assert first["errors"] == ["mp_sdk_expected_normalized"]
    assert repeated["error"] == "taxonomy_mp_repeated_validation"
    assert repeated["stop_required"] is True
    assert len(calls) == 1


@pytest.mark.parametrize(("content", "code"), [
    (b"oversized", "mp_reference_document_too_large"),
    (b"\xff", "mp_reference_document_invalid"),
])
def test_reference_document_errors_reach_taxonomy_tool_from_real_sdk(
    monkeypatch,
    taxonomy,
    observation,
    taxonomy_service,
    tmp_path,
    content,
    code,
):
    _write_reference_page(tmp_path, content)
    reference = MpReferenceSearch(tmp_path, max_document_bytes=3)
    monkeypatch.setattr(mp_tools, "get_reference_search", lambda: reference)
    session = TaxonomySession("task", observation.raw_evidence, observation, taxonomy, run_id="test", case_id="case")
    registry = {item.name: item for item in tools.build_tools(session, taxonomy_service, target_mode="mp")}

    result = registry["get_mp_siem_reference_page"].invoke({"page": "doc"})

    assert result["ok"] is False
    assert result["error"] == code


def test_reference_path_escape_reaches_taxonomy_tool_from_real_sdk(
    monkeypatch,
    taxonomy,
    observation,
    taxonomy_service,
    tmp_path,
):
    _write_reference_page(tmp_path, b"safe")
    manifest_path = tmp_path / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["documents"][0]["markdown"] = "../outside.md"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(mp_tools, "get_reference_search", lambda: MpReferenceSearch(tmp_path))
    session = TaxonomySession("task", observation.raw_evidence, observation, taxonomy, run_id="test", case_id="case")
    registry = {item.name: item for item in tools.build_tools(session, taxonomy_service, target_mode="mp")}

    result = registry["get_mp_siem_reference_page"].invoke({"page": "doc"})

    assert result["ok"] is False
    assert result["error"] == "mp_reference_invalid_page"


def test_reference_provider_count_mismatch_comes_from_real_sdk_guard(
    monkeypatch,
    taxonomy,
    observation,
    taxonomy_service,
    tmp_path,
):
    class IncompleteClient:
        embeddings = None

        def __init__(self):
            self.embeddings = self

        def create(self, *, model, input):
            return SimpleNamespace(data=[])

    _write_reference_page(tmp_path, b"safe")
    reference = MpReferenceSearch(
        tmp_path,
        embedding_client=IncompleteClient(),
        embedding_model="fake",
    )
    monkeypatch.setattr(mp_tools, "get_reference_search", lambda **kwargs: reference)
    session = TaxonomySession("task", observation.raw_evidence, observation, taxonomy, run_id="test", case_id="case")
    registry = {item.name: item for item in tools.build_tools(session, taxonomy_service, target_mode="mp")}

    result = registry["search_mp_siem_reference"].invoke({"query": "safe"})

    assert result["ok"] is True
    assert result["provider_mode"].rsplit(":", 1)[-1] == "embedding_provider_count_mismatch"


def test_sdk_filesystem_error_reaches_taxonomy_tool_from_real_sdk(
    monkeypatch,
    taxonomy,
    observation,
    taxonomy_service,
    tmp_path,
):
    normalizer = tmp_path / "normalizer-cli"
    rcc = tmp_path / "rcc"
    normalizer.write_bytes(b"")
    rcc.write_bytes(b"")
    taxonomy_path = tmp_path / "taxonomy.json"
    taxonomy_path.write_text('{"time":{"auto":false}}', encoding="utf-8")
    config = MpSiemSdkConfig(
        normalizer_cli=normalizer,
        rcc=rcc,
        taxonomy=taxonomy_path,
        knowledge_base=tmp_path,
    )
    monkeypatch.setattr(mp_tools, "get_mp_siem_sdk", lambda: MpSiemSdk())
    monkeypatch.setattr(mp_tools, "config_from_env", lambda: config)
    session = TaxonomySession("task", observation.raw_evidence, observation, taxonomy, run_id="test", case_id="case")
    registry = {item.name: item for item in tools.build_tools(session, taxonomy_service, target_mode="mp")}
    original_open = Path.open

    def denied(self, *args, **kwargs):
        if self == taxonomy_path:
            raise PermissionError("denied")
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", denied)
    result = registry["validate_mp_formula"].invoke({
        "formula": "TEXT = 'raw'",
        "evidence": [{"case_id": "one", "raw": "raw-one"}],
    })

    assert result["ok"] is False
    assert result["errors"][0].split(":", 1)[0] == "mp_sdk_filesystem_failed"
