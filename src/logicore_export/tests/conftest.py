import hashlib

import pytest

from logicore_export import XpFormula


@pytest.fixture
def formula_factory():
    def make(
        artifact_id: str,
        parser_id: str,
        taxonomy_release: int,
        formula: str,
    ) -> XpFormula:
        return XpFormula(
            artifact_id=artifact_id,
            parser_id=parser_id,
            taxonomy_release=taxonomy_release,
            taxonomy="mp_siem_8.0",
            formula_sha256=hashlib.sha256(formula.encode("utf-8")).hexdigest(),
            formula=formula,
        )

    return make
