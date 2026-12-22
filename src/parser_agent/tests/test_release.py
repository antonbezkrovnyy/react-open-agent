import json
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

from tests.examples.cisco_registry import publish_cisco


@pytest.mark.acceptance
def test_fresh_process_full_cisco_replay(postgres_registry):
    publish_cisco()
    run_name = "pytest-bricks-replay"
    paths = [
        Path("tmp") / f"{run_name}.progress.jsonl",
        Path("tmp") / f"{run_name}.replay.summary.json",
        Path("tmp") / f"{run_name}.initial.summary.json",
    ]
    environment = dict(os.environ)
    environment["PARSER_AI_API_KEY"] = "offline-test"
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "parser_agent.entrypoints.corpus", str(Path(__file__).resolve().parent / "data" / "artifact_cisco_firewall.log"), "--run-name", run_name],
            # 1763 RAW replayed twice with per-line JSONL flush. The original 120 s
            # was an arbitrary smoke budget and is flaky on a loaded Windows host.
            cwd=Path.cwd(), env=environment, capture_output=True, text=True, timeout=600, check=False,
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
        summary = json.loads(paths[1].read_text(encoding="utf-8"))
        assert summary["ok"] is True
        assert summary["covered_this_run"] == 1763
        assert summary["model_calls"] == 0
        assert summary["total_tokens"] == 0
        assert summary["uncovered_lines"] == []
        assert summary["ambiguous_lines"] == []
        assert summary["release"] == 1
        assert summary["families"] == 3
        assert summary["parsers"] == 11
    finally:
        for path in paths:
            path.unlink(missing_ok=True)


@pytest.mark.acceptance
def test_tree_is_generated_from_active_release(postgres_registry, monkeypatch):
    publish_cisco()
    name = "pytest-bricks-tree"
    summary_path = Path("tmp") / f"{name}.replay.summary.json"
    html_path = Path("tmp") / f"{name}.html"
    svg_path = Path("tmp/visualizations") / f"{name}-tree.svg"
    components_path = Path("tmp/visualizations") / f"{name}-components.svg"
    summary_path.write_text(json.dumps({
        "total_lines": 1763,
        "covered_this_run": 1763,
        "model_calls": 0,
        "total_tokens": 0,
        "duration_seconds": 1,
        "usage": {parser.parser_id: len(parser.evidence) for parser in postgres_registry.load_active().parsers},
    }), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["registry_visualize.py", "--name", name])
    try:
        from parser_agent.entrypoints import visualize
        visualize.main()
        root = ET.parse(svg_path).getroot()
        assert root.tag.endswith("svg")
        assert len(root.findall(".//{http://www.w3.org/2000/svg}rect")) == 20
        svg = svg_path.read_text(encoding="utf-8")
        assert "TCP / UDP + порты" in svg
        assert "ASA без host" in svg
        components_root = ET.parse(components_path).getroot()
        assert components_root.tag.endswith("svg")
        components = components_path.read_text(encoding="utf-8")
        assert "ParserDefinition" in components
        assert "Atom / Literal" in components
        report = html_path.read_text(encoding="utf-8")
        assert 'id="registry-data"' in report
        assert "cisco.106023" in report
        assert "cisco.106100" in report
        assert "ipssi.kv" in report
        assert "<script src=" not in report
        assert "\\u003c132\\u003e" in report
    finally:
        summary_path.unlink(missing_ok=True)
        html_path.unlink(missing_ok=True)
        svg_path.unlink(missing_ok=True)
        components_path.unlink(missing_ok=True)


def test_tree_keeps_unknown_vendor_parser():
    from parser_agent.entrypoints.visualize import semantic_tree
    tree = semantic_tree([{"raw": "custom event", "parser_id": "custom.auth"}], 1)
    assert tree["children"][0]["title"] == "Other parsers"
    assert tree["children"][0]["children"][0]["parser_id"] == "custom.auth"


def test_tree_groups_junos_by_verdict():
    from parser_agent.entrypoints.visualize import semantic_tree
    observations = [
        {"raw": "<14>Feb  1 16:39:18 host RT_FLOW: RT_FLOW_SESSION_DENY: session denied 1.1.1.1/1->2.2.2.2/2 None 6(0) DENY_ALL z z UNKNOWN UNKNOWN user reth1", "parser_id": "juniper_srx.rt_flow_session_deny_all"},
        {"raw": "<14>Feb  1 16:39:18 host RT_FLOW: RT_FLOW_SESSION_DENY: session denied 1.1.1.1/1->2.2.2.2/2 None 6(0) DENY z z UNKNOWN UNKNOWN user reth1", "parser_id": "juniper_srx.rt_flow_session_deny"},
    ]
    tree = semantic_tree(observations, 2)
    juniper = tree["children"][0]
    assert juniper["title"] == "Juniper SRX"
    assert juniper["count"] == 2
    assert {branch["title"] for branch in juniper["children"]} == {
        "RT_FLOW_SESSION_DENY · DENY", "RT_FLOW_SESSION_DENY · DENY_ALL",
    }
