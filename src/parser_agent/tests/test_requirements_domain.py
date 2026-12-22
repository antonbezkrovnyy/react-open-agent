import pytest

from parser_agent.domain.models.requirements import ExtractionContract


def test_extraction_contract_rejects_invalid_decomposition():
    with pytest.raises(ValueError, match="source_capture_must_be_json_pointer"):
        ExtractionContract(type="string", source_capture="message", grammar="WORD", keep_raw=True)
    with pytest.raises(ValueError, match="grammar_required_for_capture_decomposition"):
        ExtractionContract(type="string", source_capture="$.message", keep_raw=True)
    with pytest.raises(ValueError, match="raw_capture_must_be_preserved"):
        ExtractionContract(type="string", source_capture="$.message", grammar="WORD")
    with pytest.raises(ValueError, match="keep_raw_requires_source_capture"):
        ExtractionContract(type="string", keep_raw=True)
