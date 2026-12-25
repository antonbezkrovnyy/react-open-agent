import json
from pathlib import Path
import sys

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from agent_core.error_coverage import duplicate_catalog_codes, scan_source
from agent_core.loop import RunState, scan_tool_messages
from taxonomy_agent.domain import ERROR_CATALOG
from taxonomy_agent.domain.models.errors import explain_error
from taxonomy_agent.services.reference import SUPPORTED_TAXONOMIES, load_taxonomy


PACKAGE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE_ROOT))

from scripts.error_coverage import NON_PUBLIC_EMITTERS, triage_emissions  # noqa: E402


SOURCE_ROOT = PACKAGE_ROOT / "src" / "taxonomy_agent"


def test_catalog_has_recovery_and_no_duplicate_specs():
    assert all(spec.recovery.strip() for spec in ERROR_CATALOG.values())
    assert duplicate_catalog_codes(SOURCE_ROOT / "domain" / "models" / "errors.py") == []
    assert explain_error("exchange_request_id_required").recovery
    assert explain_error("exchange_resolution_required").recovery


def test_source_emitters_are_catalogued_or_explicitly_non_public():
    public, internal, missing = triage_emissions(scan_source(SOURCE_ROOT, ERROR_CATALOG))
    assert public
    assert missing == []
    assert {(item.path, item.kind, item.literal) for item in internal} == set(NON_PUBLIC_EMITTERS)


def test_non_public_triage_does_not_hide_new_emitters(tmp_path: Path):
    (tmp_path / "sample.py").write_text(
        "def f():\n    raise ValueError('uncatalogued_test_code')\n",
        encoding="utf-8",
    )
    _, internal, missing = triage_emissions(scan_source(tmp_path, ERROR_CATALOG))
    assert internal == []
    assert [item.literal for item in missing] == ["uncatalogued_test_code"]


def test_repeated_failed_mutation_is_stopped_by_shared_tool_guard():
    call = AIMessage(content="", tool_calls=[{
        "id": "mutation-1",
        "name": "upsert_mapping",
        "args": {"mapping": {"parser_id": "cisco.test"}},
    }])
    failed = ToolMessage(
        content=json.dumps({"ok": False, "error": "taxonomy_validation_failed"}),
        tool_call_id="mutation-1",
        name="upsert_mapping",
    )
    state = RunState()
    correction = "Change the mapping before retrying"
    scan_tool_messages([call, failed], state, {"upsert_mapping"}, correction)
    assert state.pending_correction is None
    scan_tool_messages([call, failed], state, {"upsert_mapping"}, correction)
    assert state.pending_correction == correction

    with pytest.raises(RuntimeError) as repeated:
        scan_tool_messages([call, failed], state, {"upsert_mapping"}, correction)
    assert str(repeated.value) == "repeated_failed_tool_operation"


def test_unknown_bundled_taxonomy_uses_public_scope_error():
    with pytest.raises(ValueError, match="taxonomy_reference_scope_mismatch") as raised:
        load_taxonomy("mp_siem_unknown")
    assert str(raised.value) == (
        f"taxonomy_reference_scope_mismatch:expected={SUPPORTED_TAXONOMIES}:actual=mp_siem_unknown"
    )
