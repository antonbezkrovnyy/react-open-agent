import json

import pytest
from pydantic import BaseModel, ValidationError, model_validator

from parser_registry.agent.loop import validation_error_details, validation_error_response


class FailingModel(BaseModel):
    value: int

    @model_validator(mode="after")
    def check(self):
        raise ValueError("value is not acceptable")


def test_validation_error_details_are_json_safe():
    with pytest.raises(ValidationError) as captured:
        FailingModel(value=1)
    assert isinstance(captured.value.errors()[0]["ctx"]["error"], ValueError)

    details = validation_error_details(captured.value)
    assert json.loads(json.dumps(details)) == details
    assert "value is not acceptable" in json.dumps(details)

    response = json.loads(validation_error_response(captured.value))
    assert response["ok"] is False
    assert response["error"] == "invalid_response"
    assert response["invalid_parameters"][0]["parameter"] == "arguments"
    assert "value is not acceptable" in response["invalid_parameters"][0]["problem"]
