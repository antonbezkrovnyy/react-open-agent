import hashlib

import httpx
import pytest

from logicore_export.errors import ERROR_CATALOG, FormulaSourceError, FormulaSourceModeError
from logicore_export.sources import TaxonomyFormulaSource


FORMULA = "TEXT = '{$a=WORD}'\nmsgid = $a\n"


def test_taxonomy_source_reads_latest_formula_contract():
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={
            "ok": True,
            "items": [{
                "artifact_id": "artifact-1",
                "parser_id": "parser.a",
                "taxonomy_release": 8,
                "taxonomy": "mp_siem_8.0",
                "formula_sha256": hashlib.sha256(FORMULA.encode("utf-8")).hexdigest(),
                "formula": FORMULA,
            }],
        })

    source = TaxonomyFormulaSource(
        "http://taxonomy.internal/",
        bearer_token="upstream-secret",
        transport=httpx.MockTransport(handler),
    )
    items = source.latest_formulas()

    assert len(items) == 1
    assert items[0].artifact_id == "artifact-1"
    assert items[0].formula == FORMULA
    assert requests[0].url.path == "/v1/mp-artifacts/latest-formulas"
    assert requests[0].headers["authorization"] == "Bearer upstream-secret"


@pytest.mark.parametrize(("payload", "supported"), [
    ({"ok": True, "mode": "mp", "target_mode": "mp"}, True),
    ({"ok": True, "mode": "factory", "target_mode": "native"}, False),
    ({"ok": True, "mode": "mp", "target_mode": "native"}, False),
])
def test_taxonomy_source_checks_lightweight_mp_readiness(payload, supported):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=payload)

    source = TaxonomyFormulaSource(
        "http://taxonomy.internal", bearer_token="upstream-secret", transport=httpx.MockTransport(handler),
    )
    if supported:
        assert source.check_readiness() is None
    else:
        with pytest.raises(FormulaSourceModeError) as caught:
            source.check_readiness()
        assert caught.value.code == "logicore_export_source_unsupported"
    assert [item.url.path for item in requests] == ["/health/ready"]
    assert requests[0].headers["authorization"] == "Bearer upstream-secret"


@pytest.mark.parametrize("payload", [
    {"ok": False, "items": []},
    {"ok": True},
    {"ok": True, "items": {}},
    {"ok": True, "items": [{"artifact_id": "broken"}]},
])
def test_taxonomy_source_rejects_invalid_contract(payload):
    source = TaxonomyFormulaSource(
        "http://taxonomy.internal",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload)),
    )

    with pytest.raises(FormulaSourceError) as caught:
        source.latest_formulas()

    assert caught.value.code == "logicore_export_source_failed"
    assert "logicore_export_source_failed" in ERROR_CATALOG


def test_taxonomy_source_hides_upstream_http_details():
    source = TaxonomyFormulaSource(
        "http://taxonomy.internal",
        transport=httpx.MockTransport(lambda _: httpx.Response(503, text="secret upstream detail")),
    )

    with pytest.raises(FormulaSourceError) as caught:
        source.latest_formulas()

    assert caught.value.exception_type == "HTTPStatusError"
    assert "secret upstream detail" not in str(caught.value)
