"""Behavioral pins for shared Exchange response error emitters."""

import pytest

from agent_core.exchange import ExchangeResponse
from normalization_agent.domain.models.errors import explain_error


@pytest.mark.parametrize(("payload", "code"), [
    ({"request_id": " ", "resolution": "done"}, "exchange_request_id_required"),
    ({"request_id": "request-1", "resolution": " "}, "exchange_resolution_required"),
])
def test_exchange_response_requirements_have_real_validation_errors(payload, code):
    with pytest.raises(ValueError) as rejected:
        ExchangeResponse.model_validate(payload)

    assert code in str(rejected.value)
    assert explain_error(code).recovery
