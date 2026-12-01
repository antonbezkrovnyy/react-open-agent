import json
from pathlib import Path

import pytest

import agent as agent_module
import corpus
import dag_adapter
import dag_runner
import semantic
import storage
import tools


FIXTURE = json.loads(Path("fixtures/dag/lifecycle_cases.json").read_text(encoding="utf-8"))
PATTERNS = {item["name"]: item for item in FIXTURE["patterns"]}


@pytest.fixture(autouse=True)
def research_database(tmp_path, monkeypatch):
    monkeypatch.setenv("RESEARCH_DB", str(tmp_path / "lifecycle.db"))
    monkeypatch.setattr(tools.semantic, "index_family", lambda *args: None)
    monkeypatch.setattr(tools.semantic, "index_grok", lambda *args: None)


def family_arguments(spec: dict, evidence: list[str] | None = None) -> dict:
    return {
        "family_id": spec["family_id"],
        "revision": spec["revision"],
        "patterns": FIXTURE["patterns"],
        "layers": spec["layers"],
        "record_schema": spec["record_schema"],
        "evidence": evidence or spec["evidence"],
        "family_description": {
            "summary": f"{spec['family_id']} semantics",
            "event_semantics": "synthetic lifecycle event",
            "envelope_and_payload": "envelope and message",
            "dispatch": "stable message grammar",
            "applicability": "documented evidence only",
            "exclusions": "other message grammars",
        },
        "parser_description": {
            "summary": f"{spec['family_id']} parser",
            "input_contract": "synthetic RAW",
            "layering": "envelope then message",
            "output_contract": "documented captures",
            "revision_reason": "lifecycle validation",
            "regression_and_limitations": "fixture evidence",
        },
        "constraints": spec["constraints"],
    }


def save_family(name: str, evidence: list[str] | None = None) -> dict:
    return tools.save_parser_family.invoke(family_arguments(FIXTURE["families"][name], evidence))


def test_save_search_and_neighborhood():
    assert save_family("base")["status"] == "saved"

    grok_result = tools.search_grok_patterns.invoke({"query": "PAYLOAD"})
    assert grok_result["patterns"]
    neighborhood = grok_result["patterns"][0]["neighborhood"]
    assert neighborhood["ok"] is True
    assert neighborhood["matches"]
    assert neighborhood["matches"][0]["center"]["name"] == "PAYLOAD"

    parser_result = tools.get_parser_neighborhood.invoke({
        "family_id": "login_result",
        "revision": 1,
    })
    assert parser_result["ok"] is True
    assert [item["role"] for item in parser_result["bundle_path"]] == [
        "envelope",
        "payload",
        "message",
    ]
    assert parser_result["related_bundles"] == ["login_result@1"]

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(semantic, "search_families_semantic", lambda query: {
        "ok": True,
        "model": "fake",
        "families": [{
            "family_id": "login_result",
            "revision": 1,
            "evidence": ["<34>alpha"],
            "description": {"summary": "login result"},
            "score": 0.99,
        }],
    })
    semantic_result = tools.semantic_search_parser_families.invoke({"query": "login result"})
    assert semantic_result["families"][0]["neighborhood"]["bundle_id"] == "login_result@1"
    monkeypatch.undo()


def test_save_validation_and_disjoint_families():
    invalid = storage.save_grok("BROKEN", r"[A-Za-z]+", "broken", ["123"], ["alpha"])
    assert invalid["ok"] is False
    assert invalid["error"] == "grok_pattern_validation_failed"
    assert storage.get_grok("BROKEN")["ok"] is False

    rejected = save_family("base", evidence=["<34>123"])
    assert rejected["ok"] is False
    assert rejected["error"] == "grok_evidence_validation_failed"
    assert storage.get_family("login_result")["ok"] is False

    assert save_family("base")["status"] == "saved"

    overlap = save_family("overlap")
    assert overlap["ok"] is False
    assert overlap["error"] == "cross_family_overlap"

    assert save_family("disjoint_ip")["status"] == "saved"


def test_failed_baseline_is_rejected_before_save():
    assert save_family("base")["status"] == "saved"
    arguments = family_arguments(FIXTURE["families"]["extended"])
    arguments["baseline"] = {
        "kind": "grok",
        "layers": FIXTURE["families"]["base"]["layers"],
        "patterns": {
            item["name"]: item["definition"]
            for item in FIXTURE["patterns"]
        },
        "record_schema": FIXTURE["families"]["base"]["record_schema"],
        "observations": [{"raw": "<34>123", "expected": {}}],
        "constraints": [],
    }

    rejected = tools.save_parser_family.invoke(arguments)

    assert rejected["ok"] is False
    assert rejected["error"] == "grok_evidence_validation_failed"
    assert rejected["details"]["baseline"]["ok"] is False


def test_extension_diagnosis_and_historical_dispatch():
    assert save_family("base")["status"] == "saved"
    expected = FIXTURE["diagnosis"]

    diagnosis = dag_adapter.diagnose(
        expected["suffix_input"],
        family_id="login_result",
        revision=1,
    )

    assert diagnosis["status"] == "failed"
    assert diagnosis["failed_node"]["node_id"] == expected["expected_failed_node"]
    assert diagnosis["input_path"] == expected["expected_input_path"]
    assert diagnosis["input_value"] == expected["expected_input_value"]
    assert diagnosis["attempts"][0]["matched"] == expected["expected_matched_prefix"]
    assert diagnosis["attempts"][0]["residual"] == expected["expected_residual"]

    assert save_family("extended")["status"] == "saved"
    latest = corpus.matching_parsers(expected["suffix_input"])
    historical = corpus.matching_parsers("<34>alpha")

    assert [(item["family_id"], item["revision"]) for item in latest] == [("login_result", 2)]
    assert [(item["family_id"], item["revision"]) for item in historical] == [("login_result", 2)]
    assert corpus.matching_revisions(
        "<34>alpha",
        [{"family_id": "login_result", "revision": 1}],
    )[0]["revision"] == 1

    neighborhood = dag_adapter.parser_neighborhood("login_result", 2)
    assert set(neighborhood["related_bundles"]) == {"login_result@1", "login_result@2"}


def test_corpus_acceptance_and_registry_audit(tmp_path, monkeypatch):
    assert save_family("base")["status"] == "saved"
    assert save_family("extended")["status"] == "saved"
    assert save_family("disjoint_ip")["status"] == "saved"
    source = tmp_path / "corpus.log"
    source.write_text(
        "<34>alpha\n<34>alpha via TLS tunnel\n<34>192.0.2.1\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(corpus, "make_agent", lambda: object())
    monkeypatch.setattr("sys.argv", ["corpus.py", "--dispatch", "dag", str(source)])

    corpus.main()

    summary_path = tmp_path / "lifecycle.summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    assert summary["total_lines"] == 3
    assert summary["covered_this_run"] == 3
    assert summary["researched_this_run"] == 0
    assert summary["model_calls"] == 0
    assert summary["uncovered_lines"] == []
    assert summary["grok_registry_issues"] == []
    assert summary["blocking_feedback"] == 0
    assert summary["families"] == 2
    assert summary["parser_revisions"] == 3


def test_atomic_grok_diagnosis():
    assert save_family("disjoint_ip")["status"] == "saved"

    result = tools.diagnose_grok.invoke({"name": "IPV4", "input": "not-ip"})

    assert result["status"] == "ok"
    assert result["matches"][0]["status"] == "failed"
    assert result["matches"][0]["failing_path"] == ["IPV4"]
    assert result["matches"][0]["attempts"][0]["confidence"] == "confirmed"
    assert result["matches"][0]["attempts"][0]["residual"] == "not-ip"


def test_sibling_evidence_diff_exposes_only_variant_span(monkeypatch):
    assert save_family("base")["status"] == "saved"
    raw = "<34>alpha via TLS tunnel"
    diagnosis = {"bundle_id": "login_result@1", "depth": 1}
    monkeypatch.delenv("PARSER_SIBLING_DIFF", raising=False)
    assert agent_module.sibling_evidence_diff(raw, diagnosis) is None
    monkeypatch.setenv("PARSER_SIBLING_DIFF", "1")

    diff = agent_module.sibling_evidence_diff(raw, diagnosis)

    assert diff["family_id"] == "login_result"
    assert diff["revision"] == 1
    sibling = diff["siblings"][0]
    assert sibling["evidence"] == "<34>alpha"
    assert sibling["common_prefix_length"] == len("<34>alpha")
    assert sibling["common_suffix_length"] == 0
    assert sibling["raw_change"] == " via TLS tunnel"
    assert sibling["evidence_change"] == ""
    assert agent_module.sibling_evidence_diff(raw, {"bundle_id": "missing@1", "depth": 1}) is None
    assert agent_module.sibling_evidence_diff(raw, {"bundle_id": "login_result@1", "depth": 0}) is None


def test_sibling_diff_rejects_explicitly_different_stable_message_id():
    family = {
        "constraints": [{"field": "msg_id", "equals": 106100}],
    }

    assert agent_module.stable_dispatch_mismatch("<132>Mar 13 2023 18:13:23 host : %ASA-4-106023: Deny", family) is True
    assert agent_module.stable_dispatch_mismatch("<132>Mar 13 2023 18:13:23 host : %ASA-4-106100: access-list", family) is False
    assert agent_module.stable_dispatch_mismatch("<132>Mar 13 2023 18:13:23 host : %PIX-4-106023: Deny", family) is True
    assert agent_module.stable_dispatch_mismatch("raw without a stable tag", family) is False
