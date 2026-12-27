import hashlib
from types import SimpleNamespace

import pytest

from normalization_agent.domain.models.registry import NormalizationSnapshot
from normalization_agent.services.mp_snapshot import build_mp_parser_snapshot
from tests.test_mp_parser_contract import OBSERVATION, RAW, profile

pytestmark = pytest.mark.mp
FORMULA_A = "TEXT = 'ASA'"
FORMULA_B = "TEXT = 'PIX'"
HASH_A = hashlib.sha256(FORMULA_A.encode("utf-8")).hexdigest()
HASH_B = hashlib.sha256(FORMULA_B.encode("utf-8")).hexdigest()


class ParserHttp:
    def __init__(self):
        self.get_calls = 0
        self.post_calls = 0

    def get(self, url, params):
        self.get_calls += 1
        parser_id = params["parser_id"]
        revision = url.rsplit("/", 1)[-1]
        formula = FORMULA_A if parser_id == "cisco_asa.syslog" else FORMULA_B
        return SimpleNamespace(status_code=200, json=lambda: {
            "ok": True,
            "parser_id": parser_id,
            "family": "cisco",
            "description": f"Parser-owned {parser_id} description",
            "negative_evidence": ["parser-owned negative"],
            "formula_sha256": revision,
            "formula": formula,
        })

    def post(self, url, json):
        self.post_calls += 1
        parser_id = "cisco_asa.syslog" if json["formula_sha256"] == HASH_A else "cisco.pix"
        return SimpleNamespace(status_code=200, json=lambda: {
            "ok": True,
            "parser_id": parser_id,
            "formula_sha256": json["formula_sha256"],
            "observation": OBSERVATION,
        })


def test_snapshot_builder_retains_all_parser_metadata_and_evidence():
    base = profile()
    first = base.normalization_profiles[0].model_copy(update={"parser_schema_version": HASH_A})
    second = first.model_copy(update={"parser_id": "cisco.pix", "parser_schema_version": HASH_B})
    normalization = NormalizationSnapshot(normalization_profiles=[first, second])
    client = ParserHttp()
    snapshot, error = build_mp_parser_snapshot(
        parser_url="http://parser:8800",
        parser_id="cisco_asa.syslog",
        raw=RAW,
        formula_sha256=HASH_A,
        normalization_snapshot=normalization,
        client=client,
        current_observation=OBSERVATION,
    )
    assert error is None
    assert snapshot is not None
    assert {parser.parser_id for parser in snapshot.parsers} == {"cisco_asa.syslog", "cisco.pix"}
    for parser in snapshot.parsers:
        assert parser.description == f"Parser-owned {parser.parser_id} description"
        assert parser.negative_evidence == ["parser-owned negative"]
        assert parser.observations[RAW] == OBSERVATION
        assert parser.formula_sha256 == (HASH_A if parser.parser_id == "cisco_asa.syslog" else HASH_B)

    second, second_error = build_mp_parser_snapshot(
        parser_url="http://parser:8800",
        parser_id="cisco_asa.syslog",
        raw=RAW,
        formula_sha256=HASH_A,
        normalization_snapshot=normalization,
        client=client,
        current_observation=OBSERVATION,
    )
    assert second_error is None
    assert second is not None
    assert client.get_calls == 2
    assert client.post_calls == 1
