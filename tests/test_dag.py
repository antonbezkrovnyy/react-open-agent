import json
from pathlib import Path
import shutil

import pytest

import dag_adapter
import dag_registry
import dag_runner
import runtime
import storage
import tools
from dag_registry import DAGRegistry, validate_grok_dag
from dag_schemas import CompositionEdge, GrokRevision, NodeRef, ParserBundle, ParserNode, ParserRevision
from schemas import RecordField


def add_grok(
    registry: DAGRegistry,
    name: str,
    definition: str,
    positive: list[str] | None = None,
    negative: list[str] | None = None,
    dependencies: dict[str, str] | None = None,
    revision: int = 1,
) -> GrokRevision:
    return registry.add_grok(GrokRevision(
        name=name,
        revision=revision,
        definition=definition,
        description=f"{name} test pattern",
        positive_examples=positive or ["alpha"],
        negative_examples=negative or ["123"],
        dependencies=dependencies or {},
    ))


def add_revision(
    registry: DAGRegistry,
    node_id: str,
    role: str,
    pattern: str | None,
    grok: dict[str, str] | None = None,
    evidence: list[str] | None = None,
    record_schema: list[RecordField] | None = None,
    family: str = "example",
    revision: int = 1,
) -> NodeRef:
    parser_revision = registry.add_revision(ParserRevision(
        node=ParserNode(node_id=node_id, role=role, semantic_family=family),
        revision=revision,
        pattern=pattern,
        grok=grok or {},
        record_schema=record_schema or [],
        evidence=evidence or [],
    ))
    return NodeRef(node_id=node_id, revision_id=parser_revision.revision_id)


def add_bundle(
    registry: DAGRegistry,
    bundle_id: str,
    nodes: list[NodeRef],
    sources: list[str],
    evidence: list[str],
    record_schema: list[RecordField] | None = None,
    family: str = "example",
    revision: int = 1,
) -> list[dict]:
    links = [
        CompositionEdge(parent=nodes[index], child=nodes[index + 1], source=sources[index])
        for index in range(len(sources))
    ]
    registry.add_bundle(ParserBundle(
        bundle_id=bundle_id,
        semantic_family=family,
        revision=revision,
        nodes=nodes,
        links=links,
        evidence=evidence,
        record_schema=record_schema or [],
    ))
    return registry.publish_bundle(bundle_id)


def test_axelnac_r040_compatibility_preserves_captures_and_source_maps(monkeypatch):
    monkeypatch.setenv("RESEARCH_DB", "research/r040-axelnac-clean-1-retry-2.db")
    registry, issues = dag_adapter.build_dag_registry()
    assert issues == []
    family = storage.get_family("freeradius_auth_login_result", 3)["family"]
    raws = Path("fixtures/axelnac/raw.log").read_text(encoding="utf-8").splitlines()

    for raw in raws:
        matches = dag_runner.matching_bundles(registry, raw)
        assert len(matches) == 1
        assert matches[0]["bundle_id"] == "freeradius_auth_login_result@3"
        expected = runtime.execute_family(family, raw)
        assert matches[0]["result"]["captures"] == expected["captures"]
        assert [item["role"] for item in matches[0]["result"]["trace"]] == [
            "envelope",
            "payload",
            "message",
        ]
        assert [item["source"] for item in matches[0]["result"]["trace"]] == [
            "$raw",
            family["layers"][1]["source"],
            "$input",
        ]


def test_matching_bundles_prefers_newest_identical_path():
    registry = DAGRegistry()
    word = add_grok(registry, "WORD", r"[A-Za-z]+")
    leaf = add_revision(
        registry,
        "message",
        "message",
        "%{WORD:value}",
        {"WORD": word.revision_id},
        ["alpha"],
    )
    assert add_bundle(registry, "example@2", [leaf], [], ["alpha"], revision=2) == []
    assert add_bundle(registry, "example@1", [leaf], [], ["alpha"], revision=1) == []

    matches = dag_runner.matching_bundles(registry, "alpha")

    assert [(item["bundle_id"], item["revision"]) for item in matches] == [("example@2", 2)]


def test_two_envelope_roots_share_one_leaf_without_new_revision():
    registry = DAGRegistry()
    payload = add_grok(registry, "PAYLOAD", r".+", ["alpha"], [])
    envelope_a = add_grok(
        registry,
        "ENVELOPE_A",
        "A:%{PAYLOAD:payload}",
        ["A:alpha"],
        ["B:alpha"],
        {"PAYLOAD": payload.revision_id},
    )
    envelope_b = add_grok(
        registry,
        "ENVELOPE_B",
        "B:%{PAYLOAD:payload}",
        ["B:alpha"],
        ["A:alpha"],
        {"PAYLOAD": payload.revision_id},
    )
    action = add_grok(registry, "ACTION", r"[A-Za-z]+", ["alpha"], ["123"])
    failure_action = add_grok(registry, "FAILURE_ACTION", "beta", ["beta"], ["alpha"])
    root_a = add_revision(
        registry,
        "syslog_rfc3164",
        "envelope",
        "%{ENVELOPE_A}",
        {"ENVELOPE_A": envelope_a.revision_id},
        ["A:alpha"],
    )
    root_b = add_revision(
        registry,
        "syslog_rfc5424",
        "envelope",
        "%{ENVELOPE_B}",
        {"ENVELOPE_B": envelope_b.revision_id},
        ["B:alpha"],
    )
    owner = add_revision(registry, "freeradius_auth", "payload", None, evidence=["alpha"])
    leaf = add_revision(
        registry,
        "login_result",
        "message",
        "%{ACTION:action}",
        {"ACTION": action.revision_id},
        ["alpha"],
    )

    assert add_bundle(registry, "bundle_a", [root_a, owner, leaf], ["payload", "$input"], ["A:alpha"]) == []
    assert add_bundle(registry, "bundle_b", [root_b, owner, leaf], ["payload", "$input"], ["B:alpha"]) == []

    assert root_a.revision_id != root_b.revision_id
    assert registry.bundles["bundle_a"].nodes[-1] == registry.bundles["bundle_b"].nodes[-1]
    assert dag_runner.execute_bundle(registry, registry.bundles["bundle_a"], "A:alpha")["captures"] == {
        "payload": "alpha",
        "action": "alpha",
    }
    assert dag_runner.execute_bundle(registry, registry.bundles["bundle_b"], "B:alpha")["captures"] == {
        "payload": "alpha",
        "action": "alpha",
    }

    other_leaf = add_revision(
        registry,
        "login_failure",
        "message",
        "%{FAILURE_ACTION:action}",
        {"FAILURE_ACTION": failure_action.revision_id},
        ["beta"],
    )
    assert add_bundle(
        registry,
        "bundle_failure",
        [root_a, owner, other_leaf],
        ["payload", "$input"],
        ["A:beta"],
    ) == []

    owner_neighborhood = registry.node_neighborhood(owner)
    assert {item["node_id"] for item in owner_neighborhood["parents"]} == {
        "syslog_rfc3164",
        "syslog_rfc5424",
    }
    assert {item["node_id"] for item in owner_neighborhood["children"]} == {
        "login_result",
        "login_failure",
    }
    leaf_neighborhood = registry.node_neighborhood(leaf)
    assert {item["node_id"] for item in leaf_neighborhood["siblings"]} == {"login_failure"}
    assert set(leaf_neighborhood["bundles"]) == {"bundle_a", "bundle_b"}
    grok_neighborhood = registry.grok_neighborhood(payload.revision_id)
    assert {item["name"] for item in grok_neighborhood["parents"]} == {"ENVELOPE_A", "ENVELOPE_B"}
    assert set(grok_neighborhood["bundles"]) == {"bundle_a", "bundle_b", "bundle_failure"}


def test_new_grok_revision_does_not_mutate_published_bundle():
    registry = DAGRegistry()
    old_grok = add_grok(registry, "NAS_CLIENT_TYPE", r"[A-Za-z._-]*", ["wlan"], ["123"], revision=1)
    old_leaf = add_revision(
        registry,
        "login_result",
        "message",
        "%{NAS_CLIENT_TYPE:client_type}",
        {"NAS_CLIENT_TYPE": old_grok.revision_id},
        ["wlan"],
    )
    assert add_bundle(registry, "old_bundle", [old_leaf], [], ["wlan"]) == []
    old_revision_id = registry.bundles["old_bundle"].nodes[0].revision_id
    old_definition = registry.grok[old_grok.revision_id].definition

    new_grok = add_grok(
        registry,
        "NAS_CLIENT_TYPE",
        r"[A-Za-z0-9._-]*",
        ["wlan-1"],
        ["123"],
        revision=2,
    )
    new_leaf = add_revision(
        registry,
        "login_result",
        "message",
        "%{NAS_CLIENT_TYPE:client_type}",
        {"NAS_CLIENT_TYPE": new_grok.revision_id},
        ["wlan-1"],
        revision=2,
    )
    registry.add_bundle(ParserBundle(
        bundle_id="new_bundle",
        semantic_family="example",
        revision=2,
        nodes=[new_leaf],
        evidence=["wlan-1"],
    ))

    assert registry.bundles["old_bundle"].status == "published"
    assert registry.bundles["old_bundle"].nodes[0].revision_id == old_revision_id
    assert registry.grok[old_grok.revision_id].definition == old_definition
    assert dag_runner.execute_bundle(registry, registry.bundles["old_bundle"], "wlan")["ok"] is True
    assert dag_runner.execute_bundle(registry, registry.bundles["old_bundle"], "wlan-1")["ok"] is False
    assert dag_runner.execute_node(registry, registry.revisions[new_leaf.revision_id], "wlan-1")["ok"] is True


def test_adapter_reuses_matching_envelope_before_publishing_new_family():
    registry = DAGRegistry()

    def family(family_id, payload_name, leaf_pattern, evidence):
        return {
            "family_id": family_id,
            "revision": 1,
            "patterns": [
                {
                    "name": "PRI",
                    "definition": r"\d+",
                    "description": "priority",
                    "positive_examples": ["34"],
                    "negative_examples": ["abc"],
                },
                {
                    "name": payload_name,
                    "definition": ".+",
                    "description": "payload",
                    "positive_examples": ["alpha"],
                    "negative_examples": [""],
                },
            ],
            "layers": [
                {
                    "name": "syslog_envelope",
                    "source": "raw",
                    "pattern": f"<%{{PRI:pri}}>%{{{payload_name}:message}}",
                },
                {"name": "message", "source": "message", "pattern": leaf_pattern},
            ],
            "stages": [],
            "record_schema": [],
            "constraints": [],
            "evidence": evidence,
        }

    first = family("first", "PAYLOAD", "alpha", ["<34>alpha"])
    second = family("second", "OTHER_PAYLOAD", "beta", ["<34>beta"])

    assert dag_adapter.adapt_family(registry, first) == []
    assert dag_adapter.adapt_family(registry, second) == []
    assert registry.bundles["first@1"].nodes[0] == registry.bundles["second@1"].nodes[0]
    assert registry.bundles["first@1"].nodes[-1] != registry.bundles["second@1"].nodes[-1]


def test_legacy_family_without_examples_uses_compatibility_bundle():
    registry = DAGRegistry()
    family = {
        "family_id": "legacy",
        "revision": 1,
        "patterns": [{
            "name": "WORD",
            "definition": r"[A-Za-z]+",
            "description": "legacy pattern",
            "positive_examples": [],
            "negative_examples": [],
        }],
        "layers": [{"name": "message", "source": "raw", "pattern": "%{WORD:value}"}],
        "stages": [],
        "record_schema": [],
        "constraints": [],
        "evidence": ["alpha"],
    }

    assert dag_adapter.adapt_family(registry, family) == []
    bundle = registry.bundles["legacy@1"]

    assert bundle.compatibility["family"] == family
    assert dag_runner.execute_bundle(registry, bundle, "alpha")["captures"] == {"value": "alpha"}


def test_pipeline_compatibility_diagnosis_uses_raw_context():
    registry = DAGRegistry()
    family = {
        "family_id": "pipeline_legacy",
        "revision": 1,
        "patterns": [],
        "layers": [],
        "stages": [{
            "name": "message",
            "codec": "grok",
            "source": "raw",
            "params": {"pattern": "%{WORD:value}", "patterns": {"WORD": "[A-Za-z]+"}},
        }],
        "record_schema": [{
            "name": "value",
            "category": "dynamic",
            "type": "string",
            "required": True,
            "source": "$.message.value",
        }],
        "constraints": [],
        "evidence": ["alpha"],
    }
    assert dag_adapter.adapt_family(registry, family) == []

    diagnosis = dag_runner.diagnose(registry, "123")

    assert diagnosis["status"] == "failed"
    assert diagnosis["bundle_id"] == "pipeline_legacy@1"
    assert diagnosis["failed_node"]["node_id"] == "compat:pipeline_legacy@1"
    assert diagnosis["input_path"] == "$raw"
    assert diagnosis["input_value"] == "123"


def pipeline_text_family() -> dict:
    return {
        "family_id": "quoted_text",
        "revision": 1,
        "patterns": [],
        "layers": [],
        "stages": [
            {
                "name": "envelope",
                "codec": "grok",
                "source": "raw",
                "params": {"pattern": "%{PAYLOAD:payload}", "patterns": {"PAYLOAD": ".+"}},
            },
            {
                "name": "payload",
                "codec": "csv",
                "source": "stages.envelope.fields.payload",
                "params": {
                    "delimiter": ",",
                    "label_separator": ":",
                    "quotechar": "\"",
                    "strip_values": True,
                },
            },
        ],
        "record_schema": [{
            "name": "B",
            "category": "dynamic",
            "type": "string",
            "required": True,
            "source": "$.payload.B",
        }],
        "constraints": [],
        "evidence": ['A:alpha,B:"beta,gamma"'],
    }


def test_pipeline_compatibility_allows_delimiters_in_text_values():
    registry = DAGRegistry()

    assert dag_adapter.adapt_family(registry, pipeline_text_family()) == []


def test_pipeline_codec_quality_still_rejects_nested_json():
    issues = dag_runner.registry_quality.extraction_quality_issues(
        pipeline_text_family(),
        {"B": '{"nested":true}'},
    )

    assert issues[0]["error"] == "structured_terminal_bypass"
    assert issues[0]["candidates"][0]["format"] == "json"


def test_matching_parsers_can_use_valid_bundles_despite_invalid_drafts(monkeypatch):
    registry = DAGRegistry()
    grok = add_grok(registry, "WORD", r"[A-Za-z]+")
    node = add_revision(
        registry,
        "message",
        "message",
        "%{WORD:value}",
        grok={grok.name: grok.revision_id},
        evidence=["alpha"],
    )
    assert add_bundle(registry, "example@1", [node], [], ["alpha"]) == []
    monkeypatch.setattr(
        dag_adapter,
        "cached_dag_registry",
        lambda: (registry, [{"error": "invalid_draft", "bundle_id": "broken@1"}]),
    )

    with pytest.raises(RuntimeError, match="DAG adapter issues"):
        dag_adapter.matching_parsers("alpha")

    matches = dag_adapter.matching_parsers("alpha", allow_partial=True)
    assert [match["bundle_id"] for match in matches] == ["example@1"]


def test_envelope_reuse_requires_all_original_captures():
    registry = DAGRegistry()
    pri = add_grok(registry, "PRI", r"[0-9]+", positive=["34"], negative=["alpha"])
    word = add_grok(registry, "WORD", r"[A-Za-z]+")
    revision = add_revision(
        registry,
        "envelope:syslog",
        "envelope",
        "<%{PRI:hostname}>%{WORD:body}",
        grok={"PRI": pri.revision_id, "WORD": word.revision_id},
        evidence=["<34>alpha"],
    )

    assert dag_adapter.reuse_envelope(registry, ["<34>alpha"], "body", {"hostname", "body"}, ["alpha"]) is registry.revisions[revision.revision_id]
    assert dag_adapter.reuse_envelope(registry, ["<34>alpha"], "body", {"host", "body"}, ["alpha"]) is None
    assert dag_adapter.reuse_envelope(registry, ["<34>alpha"], "body", {"hostname", "body"}, ["beta"]) is None


def test_cisco_r040_scoped_message_captures_match_flat_execution(monkeypatch, tmp_path):
    database = tmp_path / "cisco-r020.db"
    shutil.copy("research/r020-corpus.db", database)
    monkeypatch.setenv("RESEARCH_DB", str(database))
    registry, issues = dag_adapter.build_dag_registry()
    assert issues == []
    mismatches = []
    checked = 0

    for bundle in registry.bundles.values():
        family = storage.get_family(bundle.semantic_family, bundle.revision)["family"]
        for raw in bundle.evidence:
            checked += 1
            expected = runtime.execute_family(family, raw)
            actual = dag_runner.execute_bundle(registry, bundle, raw)
            if expected["captures"] != actual["captures"] or expected["ok"] != actual["ok"]:
                mismatches.append(bundle.bundle_id)

    assert checked == 34
    assert mismatches == []


def load_fixture(name: str) -> dict:
    return json.loads(Path(f"fixtures/dag/{name}").read_text(encoding="utf-8"))


def test_grok_revision_diagnosis_fixtures():
    fixture = load_fixture("grok_cases.json")
    registry = DAGRegistry()
    pattern_ids = {}
    for item in fixture["patterns"]:
        pattern_ids[item["name"]] = add_grok(
            registry,
            item["name"],
            item["definition"],
            item["positive_examples"],
            item["negative_examples"],
        ).revision_id

    for case in fixture["cases"]:
        if case.get("revision_name") == "IPV4":
            revision = registry.grok[pattern_ids["IPV4"]]
        else:
            revision = registry.add_grok(GrokRevision(
                name=case["revision_name"],
                revision=1,
                definition=case["pattern"] if case.get("revision_name") != "IPV4" else "(?:\\d{1,3}\\.){3}\\d{1,3}",
                description=case["name"],
                positive_examples=[case["input"]],
                negative_examples=["__no_match__"],
                dependencies={
                    name: pattern_ids[name]
                    for name in storage.grok_dependencies(case["pattern"])
                },
            ))

        result = dag_runner.diagnose_grok(registry, revision.revision_id, case["input"])

        assert result["status"] == case["expected_status"], case["name"]
        if case["expected_status"] == "failed":
            assert result["failing_path"] == case["expected_failing_path"], case["name"]
            assert result["attempts"][0]["confidence"] == case["expected_confidence"], case["name"]
            if "expected_residual" in case:
                assert result["attempts"][0]["residual"] == case["expected_residual"], case["name"]


def test_composition_diagnosis_fixtures():
    fixture = load_fixture("composition_cases.json")
    registry = DAGRegistry()
    patterns = {}
    for item in fixture["patterns"]:
        patterns[item["name"]] = add_grok(
            registry,
            item["name"],
            item["definition"],
            item["positive_examples"],
            item["negative_examples"],
            {"PAYLOAD": patterns["PAYLOAD"]} if item["name"] in {"ENVELOPE_A", "ENVELOPE_B"} else {},
        ).revision_id
    root_a = add_revision(
        registry,
        "syslog_rfc3164",
        "envelope",
        "%{ENVELOPE_A}",
        {"ENVELOPE_A": patterns["ENVELOPE_A"]},
        ["A:alpha"],
    )
    root_b = add_revision(
        registry,
        "syslog_rfc5424",
        "envelope",
        "%{ENVELOPE_B}",
        {"ENVELOPE_B": patterns["ENVELOPE_B"]},
        ["B:alpha"],
    )
    owner = add_revision(registry, "freeradius_auth", "payload", None, evidence=["alpha"])
    leaf = add_revision(
        registry,
        "login_result",
        "message",
        "%{ACTION:action}",
        {"ACTION": patterns["ACTION"]},
        ["alpha"],
    )
    assert add_bundle(registry, "bundle_a", [root_a, owner, leaf], ["message", "$input"], ["A:alpha"]) == []
    assert add_bundle(registry, "bundle_b", [root_b, owner, leaf], ["message", "$input"], ["B:alpha"]) == []

    for case in fixture["cases"]:
        result = dag_runner.diagnose(registry, case["input"], bundle_ids=[case["bundle_id"]])

        assert result["status"] == case["expected_status"], case["name"]
        if case["expected_status"] == "matched":
            assert result["result"]["captures"] == case["expected_captures"], case["name"]
        else:
            assert result["failed_node"]["node_id"] == case["expected_failed_node"]
            assert result["parent"]["node_id"] == case["expected_parent_node"]
            assert result["input_path"] == case["expected_input_path"]
            assert result["input_value"] == case["expected_input_value"]
            assert result["attempts"][0]["matched"] == case["expected_matched_prefix"]
            assert result["attempts"][0]["residual"] == case["expected_residual"]
        if case.get("expected_shared_leaf"):
            assert registry.bundles["bundle_a"].nodes[-1] == registry.bundles["bundle_b"].nodes[-1]


def test_grok_prefix_diagnosis_returns_unmatched_suffix():
    result = dag_runner.grok.diagnose_pattern("alpha", "alpha-beta", {})

    assert result["ok"] is True
    assert result["matched"] == "alpha"
    assert result["residual"] == "-beta"
    assert result["span"] == [0, 5]


def test_node_diagnosis_returns_failed_node_parent_and_residual():
    registry = DAGRegistry()
    pri = add_grok(registry, "PRI", r"\d+", ["34"], ["abc"])
    payload = add_grok(registry, "PAYLOAD", ".+", ["alpha"], [])
    root = add_revision(
        registry,
        "syslog",
        "envelope",
        "<%{PRI:pri}>%{PAYLOAD:message}",
        {"PRI": pri.revision_id, "PAYLOAD": payload.revision_id},
        ["<34>alpha"],
    )
    owner = add_revision(registry, "auth", "payload", None, evidence=["alpha"])
    leaf = add_revision(registry, "login_result", "message", "alpha", evidence=["alpha"])
    assert add_bundle(registry, "login_result@1", [root, owner, leaf], ["message", "$input"], ["<34>alpha"]) == []

    diagnosis = dag_runner.diagnose(registry, "<34>alpha-beta")

    assert diagnosis["status"] == "failed"
    assert diagnosis["depth"] == 2
    assert diagnosis["failed_node"]["node_id"] == "login_result"
    assert diagnosis["parent"]["node_id"] == "auth"
    assert diagnosis["input_path"] == "message"
    assert diagnosis["input_value"] == "alpha-beta"
    assert diagnosis["parent_captures"]["pri"] == "34"
    assert diagnosis["parent_captures"]["message"] == "alpha-beta"
    assert diagnosis["attempts"][0]["matched"] == "alpha"
    assert diagnosis["attempts"][0]["residual"] == "-beta"
    assert diagnosis["attempts"][0]["span"] == [0, 5]


def test_node_diagnosis_includes_sibling_attempts():
    registry = DAGRegistry()
    pri = add_grok(registry, "PRI", r"\d+", ["34"], ["abc"])
    payload = add_grok(registry, "PAYLOAD", ".+", ["alpha"], [])
    root = add_revision(
        registry,
        "syslog",
        "envelope",
        "<%{PRI:pri}>%{PAYLOAD:message}",
        {"PRI": pri.revision_id, "PAYLOAD": payload.revision_id},
        ["<34>alpha"],
    )
    owner = add_revision(registry, "auth", "payload", None, evidence=["alpha"])
    first = add_revision(registry, "login_ok", "message", "alpha", evidence=["alpha"])
    second = add_revision(registry, "login_incorrect", "message", "alpha", evidence=["alpha"])
    assert add_bundle(registry, "first", [root, owner, first], ["message", "$input"], ["<34>alpha"]) == []
    assert add_bundle(registry, "second", [root, owner, second], ["message", "$input"], ["<34>alpha"]) == []

    diagnosis = dag_runner.diagnose(registry, "<34>alpha-beta")

    assert diagnosis["status"] == "failed"
    assert {item["bundle_id"] for item in diagnosis["attempts"]} == {"first", "second"}
    assert {item["residual"] for item in diagnosis["attempts"]} == {"-beta"}


def test_node_diagnosis_includes_atomic_grok_failure():
    registry = DAGRegistry()
    ip = add_grok(
        registry,
        "IPV4",
        r"(?:\d{1,3}\.){3}\d{1,3}",
        ["192.0.2.1"],
        ["not-ip"],
    )
    leaf = add_revision(
        registry,
        "login_result",
        "message",
        "%{IPV4:src_ip}",
        {"IPV4": ip.revision_id},
        ["192.0.2.1"],
    )
    assert add_bundle(registry, "login_result@1", [leaf], [], ["192.0.2.1"]) == []

    diagnosis = dag_runner.diagnose(registry, "not-ip")

    assert diagnosis["status"] == "failed"
    assert diagnosis["grok"][0]["failing_path"] == ["IPV4"]
    assert diagnosis["grok"][0]["attempts"][0]["confidence"] == "confirmed"
    assert diagnosis["grok"][0]["attempts"][0]["residual"] == "not-ip"


def test_dag_dispatch_rejects_opaque_ip_but_allows_explicit_ipv4():
    opaque = DAGRegistry()
    ip = add_grok(opaque, "IP_PORT", r"(?:\d{1,3}\.){3}\d{1,3}:\d+", ["192.0.2.1:443"], ["not-ip"])
    schema = [RecordField(
        name="message",
        category="dynamic",
        type="string",
        required=True,
        source="$.message",
    )]
    leaf = add_revision(
        opaque,
        "login_result",
        "message",
        "%{IP_PORT:message}",
        {"IP_PORT": ip.revision_id},
        ["192.0.2.1:443"],
        schema,
    )
    issues = add_bundle(
        opaque,
        "login_result@1",
        [leaf],
        [],
        ["192.0.2.1:443"],
        record_schema=schema,
    )

    assert issues[0]["error"] == "structured_terminal_bypass"
    assert opaque.bundles["login_result@1"].status == "draft"
    assert dag_runner.matching_bundles(opaque, "192.0.2.1:443") == []

    explicit = DAGRegistry()
    ip = add_grok(explicit, "IPV4", r"(?:\d{1,3}\.){3}\d{1,3}", ["192.0.2.1"], ["not-ip"])
    schema = [RecordField(
        name="src_ip",
        category="dynamic",
        type="ipv4",
        required=True,
        source="$.src_ip",
    )]
    leaf = add_revision(
        explicit,
        "login_result",
        "message",
        "%{IPV4:src_ip}",
        {"IPV4": ip.revision_id},
        ["192.0.2.1"],
        schema,
    )
    assert add_bundle(
        explicit,
        "login_result@1",
        [leaf],
        [],
        ["192.0.2.1"],
        record_schema=schema,
    ) == []
    assert len(dag_runner.matching_bundles(explicit, "192.0.2.1")) == 1


def test_composite_failure_without_prefix_does_not_blame_atoms():
    registry = DAGRegistry()
    word = add_grok(registry, "WORD", r"[A-Za-z]+", ["allow"], ["123"])
    ip = add_grok(registry, "IPV4", r"(?:\d{1,3}\.){3}\d{1,3}", ["192.0.2.1"], ["not-ip"])
    leaf = add_revision(
        registry,
        "login_result",
        "message",
        "%{WORD:action} %{IPV4:src_ip}",
        {"WORD": word.revision_id, "IPV4": ip.revision_id},
        ["allow 192.0.2.1"],
    )
    assert add_bundle(registry, "login_result@1", [leaf], [], ["allow 192.0.2.1"]) == []

    diagnosis = dag_runner.diagnose(registry, "not-ip")

    assert diagnosis["status"] == "failed"
    assert diagnosis["grok"] == []


def test_diagnose_grok_tool_returns_atomic_failure(monkeypatch):
    registry = DAGRegistry()
    add_grok(
        registry,
        "IPV4",
        r"(?:\d{1,3}\.){3}\d{1,3}",
        ["192.0.2.1"],
        ["not-ip"],
    )
    monkeypatch.setattr(dag_adapter, "cached_dag_registry", lambda: (registry, []))

    result = tools.diagnose_grok.invoke({"name": "IPV4", "input": "not-ip"})

    assert result["status"] == "ok"
    assert result["matches"][0]["status"] == "failed"
    assert result["matches"][0]["failing_path"] == ["IPV4"]
    assert result["matches"][0]["attempts"][0]["confidence"] == "confirmed"


def test_diagnose_parser_tool_returns_parent_context(monkeypatch):
    monkeypatch.setenv("RESEARCH_DB", "research/r040-axelnac-clean-1-retry-2.db")
    raw = "<34>Oct 27 2024 12:00:01 nas01 auth[123]: (457) Login incorrect (bad password): [alice] (from client nas01 port 2)"

    result = tools.diagnose_parser.invoke({
        "raw": raw,
        "family_id": "freeradius_auth_login_result",
        "revision": 1,
    })

    assert result["status"] == "failed"
    assert result["failed_node"]["node_id"] == "freeradius_auth_login_result/radius_auth_payload"
    assert "Login incorrect" in result["input_value"]
    assert result["attempts"]
    assert result["parent"]["node_id"] == "freeradius_auth_login_result"


def test_unknown_and_cyclic_dependencies_are_rejected():
    registry = DAGRegistry()
    with pytest.raises(ValueError, match="unknown_grok_dependency"):
        registry.add_grok(GrokRevision(
            name="A",
            revision=1,
            definition="%{B}",
            description="unknown dependency",
            positive_examples=["alpha"],
            negative_examples=["123"],
            dependencies={"B": "missing"},
        ))

    first = GrokRevision(
        name="A",
        revision=1,
        definition="%{B}",
        description="cycle A",
        positive_examples=["alpha"],
        negative_examples=["123"],
        dependencies={"B": "b"},
        revision_id="a",
    )
    second = GrokRevision(
        name="B",
        revision=1,
        definition="%{A}",
        description="cycle B",
        positive_examples=["alpha"],
        negative_examples=["123"],
        dependencies={"A": "a"},
        revision_id="b",
    )
    with pytest.raises(ValueError, match="grok_dependency_cycle"):
        validate_grok_dag([first, second])


def test_cross_sibling_overlap_is_rejected_and_disjoint_dispatch_is_allowed():
    registry = DAGRegistry()
    word = add_grok(registry, "WORD", r"[A-Za-z]+", ["alpha"], ["123"])
    first = add_revision(
        registry,
        "login_ok",
        "message",
        "%{WORD:action}",
        {"WORD": word.revision_id},
        ["alpha"],
    )
    second = add_revision(
        registry,
        "login_incorrect",
        "message",
        "%{WORD:action}",
        {"WORD": word.revision_id},
        ["alpha"],
    )
    assert add_bundle(registry, "first", [first], [], ["alpha"], family="one") == []

    overlaps = add_bundle(registry, "second", [second], [], ["alpha"], family="two")

    assert {item["direction"] for item in overlaps} == {
        "candidate_matches_sibling_evidence",
        "sibling_matches_candidate_evidence",
    }
    assert registry.bundles["second"].status == "draft"

    disjoint = DAGRegistry()
    first = add_revision(disjoint, "login_ok", "message", "alpha", evidence=["alpha"])
    second = add_revision(disjoint, "login_incorrect", "message", "beta", evidence=["beta"])
    assert add_bundle(disjoint, "first", [first], [], ["alpha"]) == []
    assert add_bundle(disjoint, "second", [second], [], ["beta"]) == []


def test_search_tools_include_structural_neighborhood(monkeypatch):
    monkeypatch.setenv("RESEARCH_DB", "research/r040-axelnac-clean-1-retry-2.db")

    grok_result = tools.search_grok_patterns.invoke({"query": "SYSLOG_PRI"})
    assert grok_result["patterns"]
    neighborhood = grok_result["patterns"][0]["neighborhood"]
    assert neighborhood["ok"] is True
    assert neighborhood["matches"][0]["center"]["name"] == grok_result["patterns"][0]["name"]

    parser_result = tools.get_parser_neighborhood.invoke({
        "family_id": "freeradius_auth_login_result",
        "revision": 3,
    })
    assert parser_result["ok"] is True
    assert [item["role"] for item in parser_result["bundle_path"]] == [
        "envelope",
        "payload",
        "message",
    ]
    assert set(parser_result["related_bundles"]) == {
        "freeradius_auth_login_result@1",
        "freeradius_auth_login_result@2",
        "freeradius_auth_login_result@3",
    }
